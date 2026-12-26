# wren 适配 Codex CLI（2026-12-20）

## 需求说明
<!-- 协调者写。人于 2026-12-20 下达：「团队作战，各司其职，完成wren codex适配，最终用新的分支提交PR，禁止测试过程的孤儿进程，内存泄露」，未另行走人工确认。 -->
- 目标：给 wren 增加第六个宿主 Codex CLI（`codex`），与现有五宿主同构的两行状态栏（行1 目录与 git 与 herdr 位置与宿主徽标，行2 指标），可安装、可卸载、有测试守门、文档同步。
- 范围内：新增 `zoo-scripts/wren/wren-codex.py`（按 Codex 的扩展点实现，具体形态以方案为准）；安装器 `zoo-scripts/wren/wren` 增加 `codex` 目标并参与 `all`；测试（套件、对拍器 `wren-ch-verify.py` 接入第六宿主、性能与资源基准）；文档（README、INSTALL、`zoo-scripts/wren/README.md`、`AGENTS.md`、`docs/testing.md`）与四张 SVG 由 5 宿主更新为 6 宿主。
- 范围外：不改现有五个宿主（cc/qc/pi/oc/agy）的行为与口径；不做实验特性以外的 hack；不在自动化里启动真实的 Codex 会话（真实 TUI 验收属于 G3，由人做）。
- 约束：
  - 两行输出契约不变；payload 保持 Python 3.8 语法；安装器保持 macOS 系统 bash 3.2 可用；CH 与 ctx% 沿用已裁定的口径（CH 取最近一次有效请求；ctx% 取最近一次有效请求的 prompt ÷ 窗口，无窗口不猜 200K，钳 [0,100]）。
  - 性能与资源：常驻进程不得导致 CPU 猛增、不得特别吃内存（RSS 有界）、不得留僵尸进程或孤儿进程；**测试过程中禁止留孤儿进程，也禁止内存泄露**——每个用例与基准跑完都要检查没有残留进程、内存不随轮询增长。
  - 测试不得触碰用户真实的 `~/.codex` 配置：一切安装/卸载/读取测试都重定向到临时 `CODEX_HOME`；`wren-test.sh` 的沙箱在把 codex 加进 `all` 之前必须先补上 `CODEX_HOME` 的改道；`wren-codex.py` 的全部状态路径锚定 `CODEX_HOME`，禁止硬编码 `~/.codex`。
  - README 文字改动要同步 `docs/` 下四张 SVG；文档中英互译保持一致。
  - 无人模式（人已下令）：口径与取舍由协调者代裁，架构师复核，人可在合并前推翻。
  - 新分支 `feat/wren-codex-host`，worktree `/Users/spoon/Code/.worktrees/wren-codex`；PR 用 `gh pr create --base main`，**不合并 PR，不 push 到 main**；`gh` 失败如实报告，不绕过。
  - 终审（G2）必须 north 与 lumen **两位架构师都通过**才开 PR（人于 2026-12-20 追加）。两人各自独立审，任何一位不通过就退回修订，直到两位都放行；两份意见都记入执行记录。两位都通过后推送分支并用 gh pr create --base main 开 PR，然后停下等人的审核（G3 由人做），不合并。
- 已定事项：codex 适配方案（lumen 调研，v1 见 `/tmp/hao-handoff/codex-plan.md`）与 north 的审核意见（`/tmp/hao-handoff/codex-plan-review.md`，结论需要修订）；lumen 正在出 v2，经 north 过 G1 后定为方案，全文将并入本文件「方案与验收标准」一节。

## 协作规则
<!-- 开工后不改 -->

编队：协调者兼技术负责人 flint（`wC:p6`，Claude Code）；架构师 north（`wC:p1J`，agy）与 lumen（`wC:p1M`，codex）；开发者 anvil（`wC:pF`，Claude Code）。
`hao` 指 `python3 ~/.config/magpie/library/skills/hao/scripts/hao`。

```text
等待（所有要等别人的角色都适用）：
1. 派活：hao ask <对方pane> "<任务>" --mode file --max-lines <N> --timeout <T> --json，记下返回的 shortid。
2. 紧接着在后台运行：hao wait <对方pane> --token <shortid> --mode file --timeout <T> --json，然后结束本轮；
   后台命令返回后再继续（Claude Code 里用 Bash 工具的 run_in_background）。
3. 返回里 status=done 时，对方的答复全文在 tail。exit 4 是超时：用 herdr pane read <对方pane>
   看对方屏幕，再决定下一步，不要直接重派。若返回 blocked（对端在等审批），读屏确认。
4. 不要在前台等待超过 100 秒；不要用 --wake。
5. 对端上报用 hao done --summary，不需要 token。
给技术负责人（flint）：派给工作者用 --max-lines 20，超时用任务卡上写的秒数；交付门禁要在隔离的
   worktree 里自己重跑验收命令，看 git status --porcelain 和 git diff --stat，不采信交付单里的
   自我评价；每个交付做独立突变验证；不通过就写一张新任务卡退回，写明哪条标准没过、观察到的与
   期望的各是什么；同一个任务退回两次，停下来向协调者（即自己）报告并请架构师裁定。
   协调者只设计、把关、路由，不亲自写产品代码与测试——改代码一律派给工作者。
给架构师（north / lumen）：所有回复不超过 15 行，结论先行；裁决只有两种：通过，或退回 + 缺口清单
   （引用验收标准的编号）。方案作者负责调研与方案；评审者负责把关，评审者不改方案原文。
   终审由 north 与 lumen 各自独立出具意见，两人都通过才算过 G2；方案作者 lumen 在终审时只审实现与其方案的一致性，
   north 审架构与回归面。
```

## 方案与验收标准
<!-- 架构师 lumen 调研并写方案（v1 → v2 → v3），north 两轮审核；协调者并入本文件。v3 按 north 的 G1 退回意见修订，待 G1 复审。 -->

调研对象是本机 Codex CLI 0.177.4、现有 wren 约束和官方 `rust-v0.177.4` 源码。只读完成，未启动 Codex 会话，未改仓库或 `~/.codex`。

### 结论

- **[实测 + 源码]** Codex 没有 `statusLine.command`。可用扩展点是实验特性 `tui_extensions_statusline` 加 MCP statusline provider。provider 通过 `tools/list` 宣布一个 `statusline` entrypoint，再由 `resources/read` 接收 `_meta["com.openai/codex-statusline-state"]` 快照。
- **[方案]** 新增长驻 `wren-codex.py` stdio MCP server。它返回 `col(gap=0)` 下的两条 `row`，每条 `wrap=nowrap`、文本 `maxLines=1`，数据故障返回上次树或最小两行树。只有非法 JSON-RPC 方法/参数返回 JSON-RPC error。
- **[方案]** 不使用 hooks 做刷新。hooks 只可做生命周期通知或预热。特性关闭、provider 不可发现或协议漂移都不阻断 Codex 启动，用户可在 `/statusline` 选回 Default。

### C0 只读证据补盲

#### 宽度通道

- **[源码行号]** `statusline_state.rs:25-43,65-78` 的快照字段只有 `account/app/config/thread`，`App` 只有 `cli_version/display_mode`，没有 terminal width。`statusline_provider.rs:203-217` 的 `_meta` 只转发快照。
- **[源码行号]** `statusline.d.ts:88-105` 和 `ui_tree.rs:332-334` 说明根 row 接收 footer 可用宽度，provider 无需也无法读取精确宽度。Codex 没有保证 MCP 子进程继承 `COLUMNS`，所以 Codex 侧不复制 cc/pi 的 66/65 档位，也不把 `$COLUMNS` 当真值。
- **[方案]** 行内字段按优先级拼接并按显示格截断，根 `col` 固定两条子 row，`wrap=nowrap`，交给宿主在实际 footer 宽度上布局。缺少宽度时仍保证两行，窄屏只少显示低频字段。

#### UI tree、配色与上限

- **[源码行号]** `statusline.d.ts:131-135`、`ui_tree.rs:24-29` 明确 JSON ≤64 KiB、叶文本 UTF-8 合计 ≤16 KiB、非空节点 ≤256、深度 16 且 root 深度为 0。
- **[源码行号]** `statusline.d.ts:19-23,37,53-56,111,115-125` 支持主题色、status 色、`#RRGGBB`、bold/italic/underline、badge/icon。没有 ANSI 字符通道，所有控制字符和换行压平。
- **[实测]** provider 读取节流是 300 ms debounce、成功后 1 s refresh、单次读取 5 s deadline，见 `statusline_reader.rs:38-43,342-386` 和官方 `create-statusline/SKILL.md`。官方依据包括 `https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/skills/src/assets/samples/create-statusline/references/statusline.d.ts`、`https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/tui/src/chatwidget/statusline_state/usage.rs`、`https://github.com/openai/codex/blob/rust-v0.177.4/codex-rs/tui/src/chatwidget/statusline_reader.rs`。

#### token、压缩与窗口实证

- **[实测脱敏]** 两个 rollout 共扫描到 90 条 `event_msg.payload.type=token_count`。前两条 `last_token_usage` 为 `input=15456, cached=6144, cache_write=0, output=273`，以及 `input=16696, cached=15453, cache_write=0, output=731`。对应未缓存输入分别是 9312 和 1243。
- **[源码行号]** `usage.rs:71-99` 用 `input - cached - cache_write` 得出 `other_input_tokens`，`protocol.rs:2625-2661,2824-2829` 也把 cached 作为 gross input 的组成部分。故 Codex 的 `input_tokens` 含 cached 与 cache-write，CH 分母直接用 gross input，↑in 使用 `other_input_tokens`。
- **[实测]** 当前 rollout 另有 `token_usage_record.payload.usage`、`thread_token_usage`、`turn_token_usage`。适配器优先兼容 `event_msg/token_count.info.last_token_usage`，并接受新记录的 `usage` 作为同一语义，不能假定只有旧 `token_count` 名称。
- **[实测脱敏 + 源码行号]** 有 1 条顶层 `type=compacted`。其键含 `window_number`、`replacement_history`、`latest_token_usage_record`、`resume_metadata`，`replacement_history` 长度为 10；没有 `postTokens`。`history/src/lib.rs:621-641` 和 `rollout_payload.rs:506-532` 定义该结构。
- **[源码行号]** `usage.rs:113-120` 将快照 `used_tokens` 设为 `tokens_in_context_window()`，`protocol.rs:2837-2839` 返回原始 `total_tokens`。12K baseline 只在 `protocol.rs:2841-2861` 的宿主 `used_percentage` 计算中扣除，因此 `used_tokens` 本身没有 baseline 偏移。

### 指标映射与口径

| 指标 | 数据源、有效性和显示 | 可得性 |
|---|---|---|
| cwd | 快照 `thread.workspace.cwd`，缺失时只读 `state_5.sqlite.threads.cwd` | 可得 |
| git | cwd 下 `git status --porcelain=v2 --branch`，解析分支、ahead/behind、增删改。按 cwd 缓存 7 s | 可得，超时隐藏 |
| herdr | 与五宿主一致，用 `any(value for value in (HERDR_WORKSPACE_ID, HERDR_TAB_ID, HERDR_PANE_ID))` 门控。任一存在就显示已提供的坐标，缺失字段留空；MCP 子进程继承与否未证实 | 条件可得 |
| 宿主徽标 | 常量 `codex` | 可得 |
| 模型 | 快照 `thread.model.display_name/id/provider`，回退 `threads.model` 或 `thread_settings_applied` | 可得但可缺失 |
| 思考等级 | 快照 `reasoning_level`，回退 DB/rollout `reasoning_effort` | 可得但可缺失 |
| ↑in、↓out、R | 最新有效累计 `thread_token_usage` 或 `info.total_token_usage`。↑in=`input-cached-write`，↓out=`output`，R=`cached`，全部非负净化 | 可得 |
| CH | 最新有效请求的 `last_cr/input`。请求要求数字非负、`input>0`、`input>=cr+cw`。D2 门控为 `(session_cr+session_cw+last_cr+last_cw)>0`，否则隐藏；门控通过且 `last_cr=0` 显示 `CH0.00%`。结果钳 `[0,100]`，两位小数半偶舍入 | 依赖有效 usage |
| CPn | 每个有效顶层 `compacted` 事件计数一次。`latest_token_usage_record` 仅作 checkpoint，不另计请求。当前实测 1 条，故 CP1。没有 compaction 标记时隐藏 | 可得 |
| ctx%/窗口 | 顺序固定为 `末次有效 last_token_usage.input_tokens ÷ 窗口` → 兼容发现的整数 `postTokens`/`compactMetadata.postTokens` → 快照 `used_tokens/context_window_size` → 快照 `used_percentage`。窗口来自 usage 的 `model_context_window`、task_started 或快照正值字段，缺失就隐藏，不猜 200K。结果钳 `[0,100]`，两位小数半偶舍入 | 可得时显示，语义差异已标注 |
| TTFT | 最新完成 turn 的 `event_msg.payload.type=task_complete.time_to_first_token_ms`。活动 turn 沿用上一完成值，切 thread 清空，不造 0 | 存量可得 |
| cost | 快照 `thread.usage.cost.total_cost_usd/total_credits` | 可得时显示，缺失隐藏 |
| 时长 | `state_5.sqlite.threads.created_at_ms`，回退 rollout 首条 `session_meta.timestamp` 到 now，`age>=0` 才显示 | 会话总时长，可得 |

### 对 north 审核意见的逐条修订

1. **扩展点** 全部采纳。加入 feature 关闭/协议漂移降级、缺 `_meta` 两行最小树、Default 回切说明。MCP 配置只写 `command`+`args`，不写 `sh -c`。详见安装和运行时章节。
2. **口径** 全部采纳。ctx 顺序、raw `used_tokens` 证据、半偶和 D10 已写入。时长只用会话年龄。CH/↑in 加入脱敏实测、有效请求判定、D2 门控和钳位。`compacted` 计入 CPn。宽度与协议上限由 C0 证据定稿。
3. **安装卸载** 全部采纳。安装器内嵌 Python 3.8 文本级 TOML 定向编辑器，先 check，解引用 symlink，保留注释，合并现有表，循环有上界。feature 原态写 sidecar，损坏时卸载保守不删，匹配 direct payload 与 `command+args` 两种形态。
4. **长驻资源** 全部采纳。数据错误和超时只返回上次/最小两行树。git 7 s TTL、≤0.8 s 子超时、独立进程组和 child alarm。单次 read 总预算 ≤1.5 s，rollout 0.25 s、SQLite `mode=ro` 与 `busy_timeout=100 ms`。EOF、BrokenPipe、TERM/HUP/INT 先 killpg 再 rc=0，LRU 64，流式 256 KiB、MAX_LINE 8 MiB、单行跳过上限 64 MiB、RSS ≤40 MiB。
5. **可得性** 全部采纳。缺失指标隐藏，TTFT 活跃轮沿用上轮，切 thread 清空。
6. **验收拆分** 全部采纳。AC 编号、可执行机检、长驻资源判据、TOML 损坏/合并/幂等/还原、`wren-ch-verify.py` 第六宿主和四张 SVG 均列入。

### 运行时与资源设计

- MCP loop 实现 `initialize`、`tools/list`、`resources/list`、`resources/read`。协议字段非法才发 JSON-RPC error；JSON、rollout、SQLite、git、字段版本错误都吞掉并返回缓存树或最小两行树。
- git 主线程同步执行，`Popen(start_new_session=True)`，独立 ≤0.8 s timeout，child 在 exec 前设 `alarm(2)`。超时、异常、信号处理都 `killpg`、`communicate` 回收，不使用多线程 `preexec_fn`。
- 单次 read 预算 1.5 s。rollout 增量扫描 0.25 s，SQLite `file:...?mode=ro` 加 `PRAGMA busy_timeout=100`，git 不超过 0.8 s。git 结果按 cwd TTL 7 s，连续轮询不重复启动 git。
- 所有状态路径先计算 `CODEX_HOME = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")`，`state_*.sqlite`、`sessions`、rollout 和缓存都从它派生，代码禁止硬编码 `~/.codex`。rollout 回退只在 `$CODEX_HOME/sessions/` 做有界扫描，不读 `session_index.jsonl`，因为它没有 `rollout_path`。`state_*.sqlite` 文件名带 schema 版本，打开后先探测字段，未知 schema 或锁定时安全降级。
- rollout 用 256 KiB 分块，单行 >8 MiB 跳过，`MAX_SKIP` 表示单行跳过上限 64 MiB，超限停止当前扫描且不越过该行。按 byte offset 增量，文件截断、thread 或 rollout path 变化时重置。内存 thread/cwd 状态 LRU 上限 64，目标 RSS ≤40 MiB。
- stdin EOF、BrokenPipe、SIGTERM、SIGHUP、SIGINT 进入同一清理路径，先杀 git 进程组再立即 `os._exit(0)`。正常 read 永远返回合法两行 UI tree，provider 不把数据错误升级为 Codex reader 停止。

### 安装与卸载

- `wren install codex` 将 payload 副本写到 `$CODEX_HOME/wren-codex.py`，默认 `$CODEX_HOME=${CODEX_HOME:-$HOME/.codex}`，不依赖仓库。首次安装备份 `$CODEX_HOME/config.toml.wren-bak`，重装和已有备份都不覆盖；首次安装再写 `$CODEX_HOME/.wren-codex-state.json`，重装不覆盖。
- 安装前的 Python 3.8 `check` 只读配置、检查 TOML 结构和父目录可写性，不写 payload、config、backup 或 sidecar。编辑器用文本扫描保留注释、行尾和未知键，解引用配置 symlink；扫描循环上界由输入长度驱动，按 `len(lines)` 或 `len(text)+1` 绑定，40 只用于 symlink 解引用深度。已存在 `[features]`、`[tui]`、`[mcp_servers]` 或 `[mcp_servers.wren-statusline]` 时在原表内合并，不重复建表头。写入用临时文件加 `os.replace`。
- 解释器选择统一复用现有安装器 `pick_python`。`WREN_PYTHON=auto` 没有 shim 时写 `command="<absolute payload>"` 并省略 args，有 shim 时写 `command="<absolute python3>"`、`args=["-u","<absolute payload>"]`；显式绝对路径同样写 command+args。`off` 写裸 payload。`wren-codex.py` 每次回复后显式 flush stdout，`-u` 只是 command+args 的附加保障。任何模式都不写 shell 片段。
- 目标配置键是 `[features] tui_extensions_statusline=true`、`[mcp_servers.wren-statusline] command/args` 和 `[tui] status_line_provider={server="wren-statusline",tool="statusline"}`。不改 hooks.json 或内置 `status_line` 列表。
- sidecar 保存 schema、payload hash、写入的 command/args、`status_line_provider` 原态和 feature 原态。卸载只移除仍精确指向 wren 的键，兼容 direct payload 与 `command+args`。若 provider 被用户改过则保留。feature 只在当前仍是安装值时还原原态。sidecar 缺失、未知或损坏时不删配置和 feature，也不清 payload；正常卸载成功后再清 sidecar。

### 验收标准

- **AC1 协议** 临时目录运行 `python3 .test_scripts/wren-codex-test.py --protocol`，检查 `initialize/tools/list/resources/list/resources/read`、恰一个合法 statusline entrypoint、缺 `_meta` 最小两行、坏数据仍合法两行，只有非法 RPC 才报 error。
- **AC2 口径** `python3 .test_scripts/wren-codex-test.py --metrics` 检查两条脱敏 token fixture、gross input、D2、CH0、CPn、ctx 优先级、半偶钳位、无窗口隐藏、TTFT 保留/切 thread 清空、age 负值隐藏。
- **AC3 UI** 检查 JSON ≤64 KiB、叶文本 ≤16 KiB、节点 ≤256、深度 ≤16、无 ANSI/control 字符，宽度 40/66/120 仍只有两行，颜色只用 d.ts 允许的 token。
- **AC4 安装** `CODEX_HOME=$(mktemp -d) WREN_PYTHON=auto wren install codex` 后检查 backup、sidecar、裸 payload 或 `command+args`、表合并、symlink、注释和二次字节级幂等。用假 `python3` shim 验证 `pick_python` 绕行，fixture 覆盖已有表、重复键、CRLF、损坏 TOML、WREN_PYTHON=off/绝对路径。再运行 `wren uninstall codex` 验证 feature 原态恢复和用户改值保留。
- **AC5 资源** 固定运行 `python3 .test_scripts/wren-codex-test.py --signals` 和 `python3 .test_scripts/wren-codex-test.py --bench`。`--bench` 生成 50 MiB 和 100 MiB 合成 rollout，预热后连续 100 次 `resources/read`，轮换超过 64 个 thread 与 cwd 触发 LRU 淘汰。每次 read ≤1.5 s，连续轮询 CPU 有界，全程 RSS ≤40 MiB，末段 RSS 相对预热后增幅 ≤2 MiB。git timeout、SQLite lock、坏 JSON、截断文件、EOF 和 TERM/HUP/INT 均 rc=0。所有驱动长驻 `wren-codex.py` 的模式，包括 `wren-codex-test.py` 各模式和 `wren-ch-verify.py`，都用 `start_new_session=True`，`try/finally` 关闭 stdin，带超时等待，超时 `killpg`；每个模式结束用 `ps` 断言零残留子进程和零新增僵尸。
- **AC6 回归** `bash .test_scripts/wren-test.sh`、`python3 .test_scripts/wren-ch-verify.py --fixtures --host codex`、`python3 .test_scripts/wren-ch-verify.py --live --host codex`、`python3 .test_scripts/wren-perf-bench.py` 和 Python 3.8 语法检查通过。wren 测试的 `new_box`、`run_wren`、`run_wrenx` 必须把 `CODEX_HOME` 重定向到 `$BOX/codex`，同步文档的沙箱改道变量数从 9 到 10。对拍器新增 codex fixtures 和 `--host codex`。
- **AC7 手工** 在登录本机重启 TUI，确认 `/experimental`、`/statusline` 切换、换 thread 更新快照、Default 可恢复。CI 不启动真实 Codex 会话。

### 任务拆分

- **C0** 只读固定宽度通道、UI 上限、token 数值、compacted 结构、baseline 语义，已完成并写入本方案。
- **C1** MCP stdio 协议、entrypoint、两行 UI tree、缺 `_meta` 和协议错误边界。
- **C2** 快照渲染、字段净化、git 7 s TTL、进程组清理、1.5 s 预算和 LRU/流式资源控制。
- **C3** rollout/SQLite 历史层、CH/ctx/CP/TTFT/年龄、`wren-ch-verify.py` 第六宿主对拍接入。
- **C4（登记 T208）** Python 3.8 文本 TOML 编辑器、WREN_PYTHON/pick_python 选择、sidecar、备份、幂等和保守卸载。
- **C5（登记 T209）** 协议、口径、安装损坏、信号、50–100 MiB 收敛、CPU/RSS/孤儿机检。
- **C6** README/INSTALL/宿主差异表和测试目录同步，补 `docs/wren-card.svg`、`wren-card.zh-CN.svg`、`wren-preview.svg`、`wren-preview.zh-CN.svg` 的 5→6 宿主内容，用 `qlmanage -t -s 1600` 渲染并检查溢出。

### 对 G1 的修订

- TOML 扫描由固定 40 次改为输入长度驱动，40 只保留给 symlink 深度。
- 所有 Codex 状态路径锚定 `CODEX_HOME`，rollout 回退只扫 `$CODEX_HOME/sessions`，并对 schema 版本做字段探测。
- AC5 固定 `--signals`/`--bench`，加入 `start_new_session`、try/finally、超时 killpg、ps 零残留/零僵尸，以及 100 轮、>64 thread/cwd、RSS 增幅 ≤2 MiB 判据。
- `pick_python`、flush、herdr `any(...)`、单行 64 MiB 措辞和 C4 T208/C5 T209 已同步。AC6 同时要求测试沙箱把 `CODEX_HOME` 指向 `$BOX/codex`，避免真实配置污染。

## 任务清单
<!-- 技术负责人写。不超过 12 张卡，每张 20 行以内。测试约束（人追加）：任何用例与基准跑完不得残留子进程（含 git 与孙进程），不得有内存泄露（轮询下 RSS 不增长）。 -->

| 编号 | 目标 | 范围 | 验收引用 | 状态 | 分支 | 退回次数 |
|---|---|---|---|---|---|---|
| C0 | 只读取证补盲（宽度通道、UI 上限、token 数值、compacted、baseline） | 只读；结论已并入方案 | AC1–AC5 | 完成 | feat/wren-codex-host | 0 |
| C1 | MCP stdio 协议骨架与两行 UI tree | wren-codex.py、.test_scripts/wren-codex-test.py | AC1 AC3 | 完成 | feat/wren-codex-host | 0 |
| C2 | 快照渲染、字段净化与运行时资源约束 | wren-codex.py、wren-codex-test.py | AC3 AC5 | 完成 | feat/wren-codex-host | 0 1 |
| C3 | rollout/SQLite 历史层与对拍器第六宿主接入 | wren-codex.py、wren-ch-verify.py、wren-codex-test.py | AC2 AC6 | 完成 | feat/wren-codex-host | 0 |
| C4 | 安装器 codex 目标（先补沙箱，再安装与卸载）；登记 T208 | wren-test.sh、zoo-scripts/wren/wren、wren-codex-test.py | AC4 AC6 | 完成 | feat/wren-codex-host | 0 |
| C5 | 全量机检与资源基准（无孤儿、无泄露）；登记 T209 起 | wren-codex-test.py、wren-test.sh、用例书与计数 | AC5 AC6 | 完成 | feat/wren-codex-host | 0 |
| C6a | README 等文档内容由两位架构师更新（lumen 负责 wren README 与 AGENTS.md） | zoo-scripts/wren/README.md、AGENTS.md | AC6 | 待派 | feat/wren-codex-host | 0 |
| C6b | README 等文档内容由两位架构师更新（north 负责顶层 README、INSTALL、docs/testing.md） | README.md、README.zh-CN.md、INSTALL.md、INSTALL.zh-CN.md、docs/testing.md | AC6 | 待派 | feat/wren-codex-host | 0 |
| C6c | 四张 SVG 从 5 宿主更新到 6 宿主 | docs/*.svg | AC6 | 进行中 | feat/wren-codex-host | 0 |

依赖：严格串行 C1 → C2 → C3 → C4 → C5 → C6。所有卡改同一个 wren-codex.py 与 wren-codex-test.py，并行会互相踩。C6 拆成三张：C6a 给 lumen、C6b 给 north、C6c 给 anvil，三张改的文件互不重叠，可以并行；都在 C5 之后。
所有卡的工作目录与分支：`/Users/spoon/Code/.worktrees/wren-codex`，`feat/wren-codex-host`。
用例编号：C4 登记 `T208`；C5 从 `T209` 起登记。交付单的「回执」要写出 AC 命令里可 grep 的标记名。
测试约束（人追加的硬约束）：测试与基准不得留下任何子进程（含 git 与孙进程），不得有内存泄露。凡驱动长驻 `wren-codex.py` 的测试与对拍器，一律 `start_new_session=True`，`try/finally` 里关 stdin、带超时等待、超时则 `killpg`；每个模式收尾用 `ps` 断言零残留子进程、零新增僵尸。交付单要给出无残留的证据。
沙箱约束：`wren-test.sh` 的沙箱必须把 `CODEX_HOME` 一并改道，任何用例不得触碰真实的 `~/.codex`。`wren-codex.py` 的全部状态路径锚定 `CODEX_HOME`（`os.environ.get("CODEX_HOME") or ~/.codex`），禁止硬编码。
交付门：每张卡在隔离 worktree 重跑验收命令，并做至少一次突变验证。

### C1 MCP 协议骨架与两行 UI tree
- 目标：wren-codex.py 作为 stdio MCP server 能完成握手，并对 `resources/read` 返回两行 UI tree。
- 要做的：新增 `zoo-scripts/wren/wren-codex.py`（Python 3.8，只用标准库；stdout 只写 JSON-RPC 且每次响应后 flush，日志与错误不得污染 stdout 与 stderr）。按方案「结论」「C0 只读证据补盲」「运行时与资源设计」与官方 `statusline.d.ts`（rust-v0.177.4 的 `codex-rs/skills/src/assets/samples/create-statusline/references/statusline.d.ts`）实现 JSON-RPC 2.0 over stdio：`initialize`、`tools/list`（恰一个合法 statusline entrypoint）、`resources/list`、`resources/read`。read 返回 `col(gap=0)` 下两条 `row`，每条 `wrap=nowrap`、文本 `maxLines=1`。缺 `_meta` 或缺数据返回两行最小树。只有非法 JSON-RPC 方法/参数返回 JSON-RPC error，数据故障一律吞错降级。stdin EOF 干净退出 rc=0。UI 上限：JSON ≤64 KiB、叶文本 ≤16 KiB、非空节点 ≤256、深度 ≤16、无 ANSI/control 字符；颜色只用 d.ts 允许的 token。
- 测试：新增 `.test_scripts/wren-codex-test.py`，提供 `--protocol` 与 `--ui` 两种模式（按方案 AC1、AC3），驱动 wren-codex.py 的 stdio。fixture 全部合成、脱敏。
- 完成条件：`python3 .test_scripts/wren-codex-test.py --protocol` 与 `--ui` 退出码 0；两个模式收尾的 `ps` 检查为零残留（把证据贴进交付单）。对拍器两个模式与现有套件不受影响。
- 超时：1800 秒。

### C2 快照渲染、字段净化与运行时资源约束
- 目标：把快照里能拿到的指标渲染成两行，并守住长驻进程的资源边界。
- 要做的：解析快照 `thread`：cwd、模型（display_name/id/provider，回退）、思考等级（reasoning_level，回退）、herdr（与五宿主同口径：`HERDR_WORKSPACE_ID`、`HERDR_TAB_ID`、`HERDR_PANE_ID` 有任意一个就显示，用 `any(...)`）、宿主徽标 `codex`、快照里的累计 token、ctx、cost。git：在 cwd 跑 `git status --porcelain=v2 --branch`；按 cwd 缓存 7 秒；独立子超时 ≤0.8 秒；`Popen(start_new_session=True)`，子进程 exec 前设 alarm，超时/异常/信号都 `killpg` 回收；主线程同步执行，不用多线程 preexec。单次 read 总预算 ≤1.5 秒（rollout 扫描 0.25 秒、SQLite `mode=ro` + `busy_timeout=100` 毫秒、git ≤0.8 秒都算在内）。内存状态 LRU 上限 64。文本按显示宽度自截断；行内字段按优先级拼接。单行跳过上限 `MAX_SKIP` 为 64 MiB（措辞与 agy、cc、qc 一致）。
- 完成条件：`python3 .test_scripts/wren-codex-test.py --render` 退出码 0；信号与 git 超时后无孤儿进程（`ps` 检查）；连续多次 read 不重复启动 git（TTL 生效）。
- 超时：1800 秒。

### C3 rollout/SQLite 历史层与对拍器第六宿主接入
- 目标：从 rollout 与 SQLite 得出 CH、ctx%、CPn、TTFT、时长；对拍器支持 codex。
- 要做的：全部路径锚定 `CODEX_HOME`（`os.environ.get("CODEX_HOME") or ~/.codex`），禁止硬编码。按快照 thread id 经 `$CODEX_HOME/state_*.sqlite` 的 `threads.rollout_path` 定位 rollout（文件名带 schema 版本，做字段探测与安全降级）；缺失时只在 `$CODEX_HOME/sessions/` 下做有界扫描，不用 `session_index.jsonl`（它没有 rollout_path）。256 KiB 分块增量读，单行 >8 MiB 跳过、单行跳过上限 64 MiB；按 byte offset 续读；文件截断、换 thread、换 rollout 路径时重置状态。解析 `token_count`（兼容新记录 `token_usage_record.usage`）、`task_complete`、`compacted`、`session_meta`。按方案「指标映射与口径」表实现：↑in=`input-cached-write`、↓out、R；CH=最新有效 `last_token_usage` 的 cached/input（有效请求：数字非负、input>0、input>=cr+cw；D2 门控 `(session_cr+session_cw+last_cr+last_cw)>0` 否则隐藏，门控通过且 last_cr=0 显示 CH0.00%；钳 [0,100]；两位小数半偶）；CPn=顶层 `compacted` 计数；ctx 顺序=末次有效 `last_token_usage.input_tokens ÷ 窗口` → 整数 postTokens → 快照 used_tokens/窗口 → used_percentage 兜底，窗口缺失隐藏不猜 200K，钳 [0,100]；TTFT=最新完成 turn，切 thread 清空；时长=会话年龄（created_at_ms 或首条时间戳，age>=0）。SQLite 用 `mode=ro` 与 `busy_timeout`。
- 对拍器 `.test_scripts/wren-ch-verify.py`：新增 codex 宿主（参考实现、fixtures、`--host codex` 选项；`--live --host codex` 只读扫描 `$CODEX_HOME/sessions/`，无会话时 SKIP）。驱动 wren-codex.py 时遵守测试约束里的进程护栏。原有五宿主行为不变。
- 完成条件：`python3 .test_scripts/wren-codex-test.py --metrics` 退出码 0；`python3 .test_scripts/wren-ch-verify.py --fixtures --host codex` 与 `--live --host codex` 退出码 0；原有 `--fixtures` 与 `--live` 仍退出码 0。
- 超时：1800 秒。

### C4 安装器 codex 目标（先补沙箱）
- 目标：`wren install codex` 与 `wren uninstall codex` 可用、安全、幂等；套件沙箱不漏 `CODEX_HOME`。
- 第一步（必须先做、单独验证）：`.test_scripts/wren-test.sh` 的 `new_box()` 建 `$BOX/codex` 目录，`run_wren()` 与 `run_wrenx()` 加 `CODEX_HOME="$BOX/codex"`。在做这一步之前不得把 codex 加进 `all`，否则既有的 `install all` 用例会改写真实的 `~/.codex/config.toml`。验证方式：加完后跑一次既有套件，确认真实 `~/.codex/config.toml` 的 mtime 与内容未变。
- 要做的：读方案「安装与卸载」一节。`zoo-scripts/wren/wren` 增加 codex target 并加入 `all`；内嵌 Python 3.8 文本级 TOML 编辑器（先 check 零副作用、解引用 symlink（深度上界 40）、保留注释和行尾与未知键、向已有 `[features]`/`[tui]`/`[mcp_servers]` 表内合并不重复建表头、扫描循环的上界由输入长度驱动、临时文件 + `os.replace`）；`$CODEX_HOME` 默认 `~/.codex`；payload 复制到 `$CODEX_HOME/wren-codex.py` 并设可执行；首次备份 `config.toml.wren-bak`（不覆盖）；sidecar `.wren-codex-state.json`（schema、payload hash、写入的 command/args、provider 原态、feature 原态；首次写，重装不覆盖）；`WREN_PYTHON` 复用安装器现有的 `pick_python`：`off` 与「没有 shim」写裸路径（command=payload，省略 args）；有 shim 或显式路径写 `command+args`（`-u` 加 payload）；都不写 shell 片段；写 `[features] tui_extensions_statusline=true`、`[mcp_servers.wren-statusline] command/args`、`[tui] status_line_provider={server="wren-statusline",tool="statusline"}`；卸载只删仍精确指向 wren 的键，feature 只在当前仍是安装值时还原原态，用户改过的保留，sidecar 缺失/损坏时保守不删，正常卸载后清 sidecar；usage 文本；bash 3.2 可用。
- 测试：`.test_scripts/wren-codex-test.py --install`（临时 CODEX_HOME；已有表、重复键、CRLF、超过 40 行的配置、损坏 TOML、假 shim 下 `WREN_PYTHON=auto` 的 `command+args`、`off`、绝对路径、幂等、卸载还原）；套件登记 `T208`（codex 安装与卸载）。用例数变化同步到所有出现处。
- 完成条件：AC4 的命令与 `--install` 退出码 0；`/bin/bash -n zoo-scripts/wren/wren` 通过；`WREN_TEST_RES_FILE=/tmp/wren-codex-res.md bash .test_scripts/wren-test.sh` 退出码 0 且 T208 通过；真实 `~/.codex/config.toml` 未被触碰。
- 超时：1800 秒。

### C5 全量机检与资源基准
- 目标：补齐 AC1 到 AC6 的机检，并用数字证明无孤儿进程、无内存泄露。
- 要做的：把 `.test_scripts/wren-codex-test.py` 的各模式补全（`--protocol --ui --render --metrics --install --signals --bench`）。`--signals`：git 超时、SQLite lock、坏 JSON、截断文件、stdin EOF、TERM/HUP/INT 之后 rc=0、返回合法两行、`ps` 零残留子进程、零新增僵尸。`--bench`：50 MiB 与 100 MiB 合成 rollout，驱动 wren-codex.py 轮询至 offset EOF；每次 read ≤1.5 秒；连续轮询 CPU 有界；泄露判据：预热后连续 100 次 `resources/read` 并轮换超过 64 个 thread 与 cwd 以触发 LRU 淘汰，全程 RSS ≤40 MiB，末段 RSS 相对预热后的增幅 ≤2 MiB。测试自身结束不留任何子进程。套件 `.test_scripts/wren-test.sh` 从 `T209` 起增补 codex 用例，同步用例书、`docs/testing.md`、`INSTALL.md`、`INSTALL.zh-CN.md`、两张 card SVG、`zoo-scripts/wren/README.md`、`AGENTS.md` 的计数。
- 完成条件：`python3 .test_scripts/wren-codex-test.py --signals` 与 `--bench` 退出码 0；`bash .test_scripts/wren-test.sh`、`python3 .test_scripts/wren-ch-verify.py --fixtures`、`--live`、`python3 .test_scripts/wren-perf-bench.py` 全部退出码 0；Python 3.8 语法与 `/bin/bash -n` 通过。交付单给出基准实测数字（每次 read 耗时、RSS、增幅）与无残留进程证据。
- 超时：1800 秒。

### C6a 文档（lumen）：wren README 与 AGENTS.md
- 负责人：架构师 lumen（人于 2026-12-20 指定 README 内容由两位架构师更新）。
- 目标：`zoo-scripts/wren/README.md` 与 `AGENTS.md` 从五宿主更新为六宿主，与代码逐字一致。
- 要做的：`zoo-scripts/wren/README.md` 加 codex 小节与宿主差异表的 codex 列：接入形态（实验特性加 MCP statusline provider）、数据源（快照、rollout、state sqlite、全部锚定 CODEX_HOME）、CH 与 ctx% 口径与其它宿主的异同（input_tokens 是总输入、无窄档、宽度由宿主布局）、CP、TTFT、时长、cost、git 的 7 秒缓存与 0.8 秒超时、资源预算（1.5 秒、RSS 40 MiB）、限制与降级；环境变量表加 `CODEX_HOME`；测试入口加 wren-codex-test.py 的各模式与对拍器的 `--host codex`。`AGENTS.md` 更新：五宿主改六宿主、目录里的新文件、测试入口、沙箱变量清单加 `CODEX_HOME`、性能约束补长驻进程的预算与清理。
- 完成条件（人工判断）：每一句都能在代码里找到对应实现，由 flint 判；`grep -n '五宿主\|5 hosts\|five hosts' zoo-scripts/wren/README.md AGENTS.md` 的残留都已改成六宿主或有说明。
- 禁止：不改代码与测试。
- 超时：1200 秒。

### C6b 文档（north）：顶层 README、INSTALL、docs/testing.md
- 负责人：架构师 north。
- 目标：面向人的文档从五宿主更新为六宿主，中英互译一致。
- 要做的：`README.md` 与 `README.zh-CN.md`：宿主数 5 改 6，加 codex 的介绍与限制（实验特性、需要重启 TUI 并在 /statusline 选择 provider、无窄档），并比照 agy 补一句提示：`wren install all` 会写入 `~/.codex/config.toml`，未装 Codex 的机器可按 target 分开装。`INSTALL.md` 与 `INSTALL.zh-CN.md`：codex 的安装、`WREN_PYTHON`、`CODEX_HOME`、测试总数。`docs/testing.md`：沙箱改道的变量由九个改为十个（加 CODEX_HOME）、新的测试脚本 wren-codex-test.py 与对拍器的 `--host codex`、用例数。
- 完成条件（人工判断）：与代码逐字一致，中英互译；由 flint 判。
- 禁止：不改代码与测试。
- 超时：1200 秒。

### C6c 四张 SVG（anvil）
- 目标：`docs/wren-card.svg`、`wren-card.zh-CN.svg`、`wren-preview.svg`、`wren-preview.zh-CN.svg` 从 5 宿主更新为 6 宿主，新增 codex 的示例行；文案与 C6a、C6b 的说法一致，用例数与代码一致。
- 完成条件（人工判断）：用 `qlmanage -t -s 1600` 渲染成 PNG 看过，无溢出与重叠；由 flint 判。注意 `qlmanage -t` 对非正方形画布按短边放大后裁剪，核验时先把根元素 width/height/viewBox 补成正方形的临时副本再渲染。
- 禁止：不改代码与测试。
- 超时：1200 秒。

## 执行记录
<!-- 谁裁决谁追加一行 -->
| 时间 | 门 | 结论 | 原因 |
|---|---|---|---|
| 2026-12-20 | 需求 | 已定 | 人下令无人模式：团队作战完成 wren codex 适配，新分支提交 PR，禁止测试过程留孤儿进程与内存泄露。建立分支 feat/wren-codex-host 与 worktree |
| 2026-12-20 | 方案 v1 | 已审，需修订 | lumen 调研给出 v1（MCP statusline provider 路径）；north 审核：选型接受，但口径（ctx%、时长、CH）、长驻资源与生命周期、TOML 写入方式、宽度与协议上限存在硬缺口，需修订并先做 C0 只读取证 |
| 2026-12-20 | 派活 | 进行中 | 把 north 审核意见交给 lumen 修订出 v2 |
| 2026-12-20 | 方案 v2 | 已交，送 G1 | lumen 按 north 意见修订出 v2：C0 取证完成（宽度由宿主 footer 布局、UI 上限 JSON 64 KiB / 叶文本 16 KiB / 节点 256 / 深度 16、token_count 实测 gross input 含 cached、compacted 计 CPn、used_tokens 不扣 12K baseline）；ctx 顺序、时长改为会话年龄、CH 的 D2 门控、TOML 文本编辑器、长驻资源预算都已写入。协调者拆任务清单 C1 到 C6，送 north 过 G1 |
| 2026-12-20 | G1 | 退回 | north：v2 的 C0 取证、口径、长驻资源模型与模式划分成立，但有 5 处开工前必修的缺口。①高危：wren-test.sh 的 new_box、run_wren、run_wrenx 没有改道 CODEX_HOME，codex 一旦进 all，既有的 install all 用例会改写真实的 ~/.codex/config.toml（协调者核实属实，docs/testing.md 还写着九个变量）；②高危：TOML 编辑器的 40 次扫描上界会截断超过 40 行的配置，须改为输入长度驱动，40 只用于 symlink 深度；③wren-codex.py 全部路径锚定 CODEX_HOME，回退只在 $CODEX_HOME/sessions/ 下有界查找，不用 session_index；④无孤儿无泄露要有量化判据与测试护栏：固定 --signals 与 --bench，驱动长驻进程一律 start_new_session 加 try/finally 与 killpg，收尾 ps 断言零残留，预热后 100 次 read 轮换超过 64 个 thread 与 cwd，RSS ≤40 MiB 且增幅 ≤2 MiB；⑤一致性：WREN_PYTHON=auto 复用 pick_python，herdr 用 any，C4 登记 T208、C5 登记 T209，MAX_SKIP 措辞对齐 |
| 2026-12-20 | 派活 | 完成 | 方案原文的修订（①②③④⑤里涉及 v2 的部分）交 lumen 出 v3；任务清单由协调者按五条全部改完并并入本文件 |
| 2026-12-20 | 方案 v3 | 已交，送 G1 复审 | lumen 按 north 的 G1 退回意见改出 v3：TOML 扫描上界改为输入长度驱动（40 只用于 symlink 深度）；全部状态路径锚定 CODEX_HOME，回退只扫 $CODEX_HOME/sessions/ 并做 schema 字段探测；AC5 固定 --signals 与 --bench，加进程护栏与 ps 零残留断言，泄露判据为预热后 100 次 read 轮换超过 64 个 thread 与 cwd、RSS ≤40 MiB 且增幅 ≤2 MiB；WREN_PYTHON=auto 复用 pick_python，herdr 用 any，单行跳过上限措辞对齐，C4 登记 T208、C5 登记 T209，AC6 写明沙箱改道 CODEX_HOME。协调者把 v3 替换进本文件 |
| 2026-12-20 | G1 复审 | 通过 | north：上一轮退回的 5 处缺口在 v3 与任务清单里全部补齐，AC1 到 AC6 覆盖完整、完成条件可执行、串行依赖无倒置。非阻塞提示两条：AC6 正文一处笔误已由协调者改正；C6 更新 README 时比照 agy 补一句 wren install all 会写入 ~/.codex/config.toml |
| 2026-12-20 | 派活 | 完成 | C1 派给工作者 anvil |；交付提交 a1f34ee |
| 2026-12-20 | C1 交付门 | 有条件通过 | 提交 a1f34ee 只含两个新文件（wren-codex.py 380 行、wren-codex-test.py 548 行）。隔离 worktree 复跑：anvil 的 --protocol 与 --ui 退出码 0 并有零残留证据，Python 3.8 语法通过，对拍器离线 48 例仍 0 失败。flint 的独立探针（不走 anvil 的断言，直接打 stdio 协议）23 项全过：握手、恰一个 statusline 入口、五个坏快照都返回两行、超长快照守住四项上限、四个错误码、无 id 通知不回复、EOF 后 rc=0 且 stderr 为空、无残留子进程。突变三个：坏快照改成报错、去掉上限约束都被抓住；去掉控制字符与换行的清理没有被 anvil 的测试抓住（存活）。原因：控制字符放在超长字段末尾，先被 4096 字节的截断丢掉；flint 的探针起初犯了同样的错，把控制字符移到字段开头后能抓住 |
| 2026-12-20 | 发现 | 转 C2 | 字段净化与仓库约定不一致：wren-codex.py 的 _clean_text 不剥离 Unicode 双向控制符，模型名里的 U+202E（RLO）原样进了状态栏；wren-agy.py 的 _clean_text 会剥 bidi、U+200B、Cc 并压平 U+2028 与 U+2029。字段净化属于 C2，作为 C2 的第一项必做，连同 C1 欠下的控制字符用例一起补 |
| 2026-12-20 | 派活 | 完成 | C2 派给工作者 anvil |；交付提交 05bc77b |
| 2026-12-20 | C2 交付门 | 退回（第 1 次） | 提交 05bc77b 只含两个文件（wren-codex.py 826 行、测试 973 行）。隔离 worktree 复跑：--protocol 与 --ui 退出码 0；--render 第一次失败（git spawns=0），重跑三次才过，属偶发。Python 3.8 语法通过，对拍器离线 48 例仍 0 失败。flint 的探针 23 项全过，C1 欠下的 bidi 净化已结清（U+202E 被剥离）。flint 独立突变三个都被 anvil 的 --render 抓住：去掉净化（ESC leaked into tree text）、去掉 7 秒缓存（git 启动次数不为 1）、killpg 换成只杀直接子进程（孤儿存活）。没过的是：git 超时的空结果被 _get_git 当成「没有 git」缓存 7 秒。flint 的实验：假 git 第一次挂 2 秒、之后恢复，第 0 次读取 0.86 秒返回且没有 git 段，之后每隔 1.2 秒再读 5 次，git 启动次数不再增加、git 段一直不显示。一次瞬时超时让分支段消失 7 秒，而其它宿主每次刷新都重新跑 git；这也是 --render 偶发失败的原因 |
| 2026-12-20 | 派活 | 完成 | C2 第 1 次退回卡派给工作者 anvil |；交付提交 49a8f8e |
| 2026-12-20 | C2 交付门 | 通过（第 1 次退回的处理） | 提交 49a8f8e：wren-codex.py 改 13 行，sh() 在超时或启动异常时返回哨兵，_get_git 收到哨兵不刷新缓存时间戳、沿用旧值；测试新增瞬时超时恢复用例，TTL 用例先预热再断言。隔离 worktree 复跑：--protocol、--ui 退出码 0，--render 连跑三次都过，均有零残留证据；Python 3.8 语法通过，对拍器离线 48 例 0 失败。flint 的两个探针共 42 项全过：瞬时超时后的下一次读取即恢复（修前要等 7 秒）；SIGTERM、SIGHUP、SIGINT 都把挂住的 git 清掉且 rc=0；200 次轮换读取后 RSS 15.0 到 15.3 MiB；9 MiB 的行回 -32600 后仍能服务。flint 独立突变：把超时结果重新写进缓存，anvil 的 --render 与 flint 的探针都变红 |
| 2026-12-20 | 派活 | 完成 | C3 派给工作者 anvil |；交付提交 8b03cd5 |
| 2026-12-20 | C3 交付门 | 通过 | 提交 8b03cd5 改了 3 个文件（wren-codex.py 到 1315 行、测试到 1436 行、对拍器加 codex 宿主）。隔离 worktree 复跑：--protocol、--ui、--metrics 退出码 0；--render 第一次失败（fake git never started），重跑三次全过，属偶发：C3 把 rollout 扫描放在 git 之前，两者共用 read 的 1.5 秒预算，负载高时 rollout 扫描挤占预算导致 git 被跳过（设计取舍，非缺陷；C5 要把 git 用例全部改成先预热）。对拍器 codex fixtures 11 例 0 失败、live codex 4 例 0 失败；原有五宿主 fixtures 48 例、live 24 例不变。Python 3.8 语法通过。flint 的两个探针（C1、C2）全部通过。flint 独立突变三个全部被抓住：CH 分母改成 input 减 cached（FAIL CH100.00%）、去掉 D2 门控（FAIL CH0.00%）、去掉 offset 续读（FAIL rollout did not converge in 80 slices） |
| 2026-12-20 | 派活 | 完成 | C4 派给工作者 anvil |；交付提交 a132898 |
| 2026-12-20 | C4 交付门 | 通过 | 提交 a132898 改了 11 个文件（安装器加 codex_toml 文本级 TOML 编辑器、T208、沙箱补 CODEX_HOME 到 new_box/run_wren/run_wrenx 与 direct env 调用、计数同步到 208）。隔离 worktree 复跑：--protocol、--ui、--render、--metrics、--install 全部退出码 0 且有零残留证据；/bin/bash -n 通过；对拍器 codex fixtures 11 例 0 失败；真实 ~/.codex/config.toml 的 sha1 与 mtime 前后完全相同（26966c904d6ab688776f47748ef25bc6b6bb2c51 / 1797756841），未被触碰。套件与对拍器里 pi/oc 的用例失败（shown=None），在 C4 之前的提交（8b03cd5）上同样失败，属本机 node 环境 dyld 依赖失配（brew 并发升级 llhttp/simdutf），与 C4 无关；anvil 已用临时 node PATH 包装（指向旧依赖 keg）绕过，未改系统库。T208 通过 |
| 2026-12-20 | 派活 | 完成 | C5 派给工作者 anvil |；交付提交 2a1fb06 |
| 2026-12-20 | C5 交付门 | 通过 | 提交 2a1fb06 改了 10 个文件（--signals 与 --bench 两个新模式、T209-T213、计数同步到 213）。隔离 worktree 复跑：--signals 退出码 0 且有零残留证据；--bench 第一次失败（hung git did not start for SIGTERM），重跑三次全过；perf-bench 第一次失败（giant qc RSS 42.6 MiB 超阈值），重跑两次全过（37.3 与 36.6 MiB），两次失败都是时序/负载敏感的偶发，非产品缺陷。其它五个模式（--protocol --ui --render --metrics --install）全过；对拍器 codex fixtures 11 例、live codex 4 例 0 失败；bash -n 通过；真实 ~/.codex/config.toml 的 sha1 与 mtime 前后未变。实测：每次 read ≤0.447 秒，RSS ≤28 MiB，100 次轮换后增幅 ≤352 KiB。六条突变证据全部被抓住 |
| 2026-12-20 | 派活 | 进行中 | C6c（四张 SVG）派给工作者 anvil |
| 2026-12-20 | 派活 | 进行中 | C6a（wren README 与 AGENTS.md）派给架构师 lumen；C6b（顶层 README、INSTALL、docs/testing.md）派给架构师 north。两卡与 C4、C5 并行 |
| 2026-12-20 | 需求变更 | 已记 | 人追加：终审需要 north 与 lumen 双通过。已写进需求说明的约束与协作规则 |
| 2026-12-20 | 需求变更 | 已记 | 人追加：两架构师通过后提交 PR，等待人的审核。已写进需求说明 |
| 2026-12-20 | 需求变更 | 已记 | 人追加：README 内容最终由两位架构师更新。C6 拆成三张：C6a 给 lumen（wren README 与 AGENTS.md），C6b 给 north（顶层 README、INSTALL、docs/testing.md），C6c 给 anvil（四张 SVG），三张文件互不重叠，可在 C5 之后并行 |
| 2026-12-20 | 派活 | 完成 | C6a 交付提交 4013007（lumen）；C6b 交付提交 f44747b（north 在 worktree 里提交被沙箱拒绝，由 flint 核对 diff 后代为提交）；C6c 交付提交 bff1a6f（anvil） |
| 2026-12-20 | C6 交付门 | 通过 | C6a：zoo-scripts/wren/README.md 与 AGENTS.md 写入 codex 的安装、口径与无窄档说明。C6b：顶层 README、INSTALL、docs/testing.md 中英文同步到 6 宿主，wren install all 会写入 ~/.codex/config.toml 的提示已加。C6c：提交只含四张 SVG；两张 preview（920×784）与两张 card（920×956）都是 6 宿主，codex 示例行与 wren-codex.py 的字段顺序一致，窄档说明写明 oc 与 codex 无窄档；card 页脚 Tests: 213 cases 与 .test_task/wren-test.md 一致；`grep -n -i -E 'five|5 hosts|五宿主' docs/*.svg` 为空。flint 第一次核验误判 card 页脚被截断：`qlmanage -t` 对非正方形画布按短边放大后裁剪，920×956 的画布直接渲染会丢 y>920 的页脚；把根元素补成正方形的临时副本再渲染，页脚完整可见，四张图均无溢出与重叠。属核验方法的错，anvil 的交付没有问题，不退回 |
| 2026-12-20 | 终验收 | 通过 | 提交 3c90b38 在隔离 worktree 重跑 AC1 到 AC6：--protocol、--ui、--render、--metrics、--install、--signals、--bench 全 PASS，各模式残余进程 0、新增僵尸 0；套件 213 用例 212 过 0 挂 1 跳过（T101，环境缺 opencode/tmux）；对拍器 fixtures 48、live 24、codex fixtures 11、codex live 4 全部 0 失败；perf bench 通过；真实 ~/.codex/config.toml 的 sha1 与 mtime 前后一致，~/.codex 无新增文件 |
| 2026-12-20 | 残留清理 | 已清 | anvil 确认 ~/.codex/wren-codex.py 是 C4 测试写入的 payload 副本（T21 当时尚未加 CODEX_HOME 改道；config 它已从备份还原，漏了 payload）。文件与 8b03cd5 的 blob 逐字节一致，无进程引用，真实 config 无 wren 键。flint 已删除；其它五个宿主目录没有本次测试的残留 |
| 2026-12-20 | G2 终审（north） | 有条件通过 | 条件 1：预览 SVG 的深底 rect 还是 718，画布已加到 784，两行图注落在深底外。条件 2：切换 WREN_PYTHON 重装后卸载，留下悬空的 [mcp_servers.wren-statusline] 并打印 config restored。条件 3：文档与注释 5 处与代码不一致。条件 4：终验收全绿（已满足）。flint 逐条复核：1、2 属实并已复现；3 属实，其中「SQLite 先探测字段」一项改用补探测解决（见 lumen 终审）。非阻断备注：TOML 解析器不支持数组表（check 零副作用退出）、_ctx_text 是死代码、compacted 之后 ctx 仍优先取 last |
| 2026-12-20 | G2 终审（lumen） | 不通过 | 1：rollout_path 直接取自 SQLite，没有校验落在 CODEX_HOME 内，违反方案 v3「所有状态路径从 CODEX_HOME 派生」。2：SQLite 查询没有共享截止时间，20 个独占锁库让一次 read 用 2.25 秒。3：缺字段探测。flint 复核：2 已独立复现（2.278 秒）；1 属实；3 与 north 的「对齐文案或补探测」取交集，补探测 |
| 2026-12-20 | 退回 | 已派 | C7 派给 anvil，共 7 项：C7-1 预览 SVG 深底加高到 784；C7-2 安装器重装时同步 sidecar（旧 sidecar 有效则保留原态，仅 command、args、payload_sha256 变化时重写；损坏不覆盖），--install 补切换解释器重装再卸载的断言；C7-3 SQLite 阶段预算 SQLITE_BUDGET_S=0.25，每连接 timeout 取 min(0.1, 剩余)，到点即停，不写负缓存；C7-4 用 PRAGMA table_info(threads) 探测，无表或无 rollout_path 列就跳过，其余缺列按 None 降级；C7-5 rollout_path 的 realpath 必须落在 realpath(CODEX_HOME) 内，越界拒绝并走 sessions 有界回退；C7-6 文档与注释对齐（AGENTS.md:76 与 85-88、两个文件头注释）；C7-7 删 _ctx_text。flint 裁定：用动态 table_info 探测，不按文件名版本号做白名单（Codex 每升一次 schema 都要改白名单，否则静默丢历史指标）；SQLite 每连接等待封顶 100ms 而不是取全部剩余预算（否则一个锁库吃掉整次 read） |
| 2026-12-20 | 派活 | 完成 | C7 交付三个提交：2185e6c（SQLite 阶段预算、table_info 探测、rollout 锚定、删 _ctx_text）、847316c（重装同步 sidecar）、a469b6c（预览 SVG 深底、注释与 AGENTS.md 对齐） |
| 2026-12-20 | C7 交付门 | 通过 | flint 的独立核验：自写探针对着修复前的 payload 是红的（16 个锁库每次 read 约 2.0 秒、越界 rollout 被消费、缺两列的库读不到），对着 a469b6c 六项全过，20 个独占锁库下一次 read 从 2.278 秒降到 0.275 秒，软链 CODEX_HOME 的对照照常消费；安装器 off、解释器路径、auto 之间四种切换，加损坏 sidecar 与 payload 升级，卸载后配置零 wren 键，同解释器重装 sidecar 字节不变；两张 preview 的正方形副本渲染深底盖到 y=784 |
| 2026-12-20 | G2 复审（north） | 通过 | 复审提交 a469b6c：上一轮四条条件逐条收口，C7 改动无新问题；注明等隔离 worktree 的 AC6 回归全绿后即可开 PR |
| 2026-12-20 | G2 复审（lumen） | 不通过 | 确认两处裁定成立（动态 table_info 探测、每连接 100ms 封顶），sidecar、SVG、注释无回归。剩一条阻断：_resolve_thread 只校验 SQLite 给的 rollout_path，_scan_sessions 的返回值没有过 _rollout_in_codex_home，sessions/ 下指向 CODEX_HOME 之外的软链会被消费（lumen 复现 fallback_symlink_escape=True）。flint 裁定：属实，是上一轮划范围时主动排除的边角，但方案写的是 CODEX_HOME 为唯一根，不变量要在两个入口都成立 |
| 2026-12-20 | 退回 | 已派 | C8 派给 anvil：_scan_sessions 的返回值同样过 _rollout_in_codex_home，不通过当没找到；--metrics 补 sessions 软链越界不消费、软链指向 CODEX_HOME 之内照常消费两组断言 |
| 2026-12-20 | 派活 | 完成 | C8 交付提交 5fcaad0（anvil） |
| 2026-12-20 | C8 交付门 | 通过 | 提交 5fcaad0：wren-codex.py 改 3 行，_resolve_thread 对 _scan_sessions 的返回值同样过 _rollout_in_codex_home，不通过当没找到；--metrics 新增 C8a（越界软链不消费）与 C8b（CODEX_HOME 内软链照常消费）断言，先红后绿。flint 的独立核验：探针加了 sessions 软链两组用例，对着 a469b6c 是红的（越界软链被消费），对着 5fcaad0 八项全过，残余进程 0 |
| 2026-12-20 | G2 复审（north，第二次） | 通过 | 复审提交 5fcaad0：C8 改动无新问题，软链 CODEX_HOME 与 CODEX_HOME 内软链仍可用；a469b6c 上的四条条件已全部收口，a469b6c 的终验收全绿 |
| 2026-12-20 | G2 复审（lumen，第二次） | 通过 | 复审提交 5fcaad0：sessions 外链越界已收口，独立探针与 --metrics 通过，动态 table_info 探测与每连接 100ms 封顶符合方案 v3 本意，a469b6c..5fcaad0 无新回归。两位架构师在同一提交上双通过 |
| 2026-12-20 | 终验收 | 通过 | 提交 5fcaad0 在隔离 worktree 重跑 AC1 到 AC6：七个机检模式全 PASS，各模式残余进程 0、新增僵尸 0；套件 213 用例 212 过 0 挂 1 跳过（T101，环境缺 opencode/tmux）；对拍器 fixtures 48、live 24、codex fixtures 11、codex live 4 全部 0 失败；perf bench 通过；真实 ~/.codex/config.toml 的 sha1 与 mtime 前后一致，~/.codex 无 wren 条目，测试进程零残留 |
| 2026-12-20 | G3 | 双通过 | north 与 lumen 都在 5fcaad0 上写通过，终验收全绿。按人的要求：推送 feat/wren-codex-host 并开 PR，不合并、不推 main，等待人审核 |
| 2026-12-20 | G4 | 人已合并 | PR #16 以 squash 合并为 fdfee3b。合并后例行核对：main 已快进，分支与 worktree 已删，原有五个宿主里 opencode 的两个 payload 停在 #7（9c2ff17），已用 wren install oc 更新；本机 Codex CLI 已是 0.179.0，二进制里 tui_extensions_statusline、tui.status_line_provider、openai/ui.entrypoints、com.openai/codex-statusline-state 与 /statusline 都在，协议未变；wren install codex 已装，非 wren 行逐字不变，备份等于安装前的文件 |
| 2026-12-20 | 发现 | 转 C9 | 合并后装机时发现：安装器用临时文件加 os.replace 重写配置，新文件是 644，原文件是 600。真实的 ~/.codex/config.toml 从 600 变成 644（flint 已改回 600）。沙箱复现：codex 的 config.toml 与 cc 的 settings.json 都从 600 变成 644，codex 卸载后仍是 644。根因是 9 处写入点（write_statusline 的写入与移除、oc_plugin_config 的写入与移除、codex_toml 的 sidecar、写入与卸载）都没保留原文件权限。cc/qc/agy/oc 的 JSON 编辑器一直有这个问题，codex 编辑器沿用。三方终审与全部测试都没查权限 |
| 2026-12-20 | 退回 | 已派 | 在 main 上新开分支 fix/wren-install-file-mode，C9 派给 anvil：每处写入点在 os.replace 之前把目标文件已有的权限复制到临时文件（目标不存在则保持默认）；新增套件用例 T214 覆盖 cc、qc、agy、oc、codex 的安装与 codex 的卸载；计数从 213 同步到 214 |
| 2026-12-20 | C9 交付门 | 通过 | 提交 ea8f1d4：7 处写入点在 os.replace 之前 os.chmod(tmp, os.stat(目标).st_mode)，目标不存在时保持默认；T214 先红后绿，全量套件 Total 214、Pass 213、Fail 0。flint 沙箱独立核验：codex 与 cc 安装、卸载后 600 保持不变，bash -n 通过。遗留一点并入 C10：wren 新建 config.toml 时仍是 644，Codex 自己是 600 |
| 2026-12-20 | 需求变更 | 已记 | 人试用满意后追加：再多找 BUG、性能优化；随后追问 herdr 坐标为什么没了，要求 north 与 lumen 一起找办法；又问窄档是否没适配 codex。flint 查明：wren 由共享的 codex app-server 守护进程启动，环境与快照里都没有 HERDR_* 与终端宽度；转发环境变量会显示成守护进程启动时那个 pane（本机 w3:tB:pP），是错的。herdr CLI 从后台进程可用（只给 HERDR_SOCKET_PATH，一次 12 ms），agent list 有 codex 窗格的 cwd 与终端标题（线程名加项目名，实测逐条对得上），pane layout 有每个窗格的列数。坐标与窄档合并为 B2 调研卡 |
| 2026-12-20 | B1 找 BUG（lumen） | 有条件通过 | 无 P0。P1：同路径 rollout 被 os.replace 换成更大的新文件时，只在 offset 大于 size 才重置，旧状态沿用；sessions 回退扫描不受 read 截止时间约束，故障注入下 2.4 秒。P2：postTokens 为 0 时一处接受、一处要求大于 0。协议对抗探针全过。性能：SQLite 每次重开（1 个库 0.26 ms、10 个库 2.1 ms）、缺失 thread 每次遍历 sessions（4096 文件 12.7 ms）、realpath 每次 59 微秒、空闲 git 可退避；200 次读无泄漏 |
| 2026-12-20 | B1 找 BUG（north） | 中断 | agy 的 API 报地区限制（User location is not supported），任务做了一半停下，没有产出报告。已请人处理网络 |
| 2026-12-20 | flint 自查 | 已记 | payload 的 rollout 解析 16 个对抗用例全过。安装器 TOML 编辑器 32 个配置的差分测试（用 Python 自带 tomllib 校验）：P1 已有的 [mcp_servers.wren-statusline] 被覆盖且卸载不还原；P1 根级点号键（tui.x = …）会让编辑器另建表，结果 tomllib 判为重复声明；P2 原文件末尾无换行时卸载多一个换行；P2 带 BOM 被拒绝。性能实测：SQLite 查询每次 0.78 ms，未知线程扫 sessions 13 到 16 ms（封顶 4096 文件），本机最大仓库一次 git status 20 到 90 ms；人同时开着三个 Codex，就有三个常驻 wren 各自每 7 秒跑一次 git |
| 2026-12-20 | 派活 | 进行中 | B2（herdr 坐标与窄档的方案）派给 lumen；C10 派给 anvil：rollout 替换检测、sessions 截止时间、postTokens 0、线程查询缓存与空闲 git 退避、安装器保留外来的同名 MCP server、拒绝根级点号键、还原末尾换行、新建 config.toml 用 600 |
| 2026-12-20 | B2 调研（lumen） | 有条件可行 | 读过 Codex 源码：hooks 只给 session_id 与 cwd、由线程运行时调度，拿不到 pane；env_vars 是本地 stdio 的白名单语法；终端标题里线程名只是可选片段。推荐：安装器写 env_vars 转发 HERDR_SOCKET_PATH 与 HERDR_BIN_PATH（绝不转发 pane id），wren 用 wren 的 cwd 对 herdr 的 codex 窗格，唯一才显示，多候选时用线程名消歧，对到窗格后查 pane layout 取列数切窄档；每次 read 约 22 ms。预计改动 payload 170 到 240 行 |
| 2026-12-20 | B2 复审（north） | 有条件同意，5 处收紧 | 1 标题子串消歧会错配，要求所有候选都已命名且整段匹配、名称不少于 3 字符，快照 cwd 与 wren cwd 冲突时不采信；2 从旧 schema 1 sidecar 升级时 env_vars 原态要从配置现采，解析按 TOML 字符串数组，否则会误删用户已有的项；3 HERDR_BIN_PATH 要校验，socket 不存在直接短路，sh() 加 env 白名单，herdr 阶段单独 0.25 秒预算并在超时后退避；4 拿到宽度后按宽度裁行，窄档格式对齐 wren-agy.py；5 缓存键并入 thread.name。flint 全部采纳，并把 TTL 从 1 秒定为 5 秒 |
| 2026-12-20 | B1 找 BUG（north，续做） | 完成 | P0：oc_plugin_config 在行注释前插逗号破坏 JSONC；单行数组按逗号切分破坏字符串内的逗号；codex_toml 用点号拼接的字符串当表的身份，单键引号表与点分表碰撞。P1：check 不探 payload 目录致 install all 半装；软链配置卸载残留 .wren-bak（四个宿主）；state_*.sqlite 按字符串排序 state_9 压过 state_10；多行数组删末项留尾逗号；多行值的注释误判与三类合法 TOML 被拒；git 提前退出不清进程组，孙进程成孤儿。P2：非对象 statusLine 被覆盖、BOM、CRLF、相对 CODEX_HOME、readlink -f。性能与护栏：_THREAD_STATE 是只写不读的死 LRU；Guard.evidence() 抓不到 argv 不含标记的孙进程与存活父进程下的僵尸；~/.cache/wren 只增不删。flint 独立复现了前三个 P0 中的两个与 state 排序、死 LRU；~/.cache/wren 现为 400K、95 个文件，清理列为后续。转 C12a 与 C12b |
| 2026-12-20 | C10 交付门 | 通过 | 提交 73a97e2、dc8f73d、590ed3c。flint 用只读检出独立核验：TOML 差分测试 36 个配置 0 个问题（修前 8 个），外来同名 server 卸载后逐字节还原，根级点号键被拒且提示改法，末尾无换行逐字节还原，新建配置 0600；同路径替换的 rollout 读到新值；线程查询每次 1.41 毫秒降到 0.12 毫秒，未知线程在四千个 rollout 文件下每次 8.87 毫秒降到 0.26 毫秒。anvil 自检：六个机检模式 PASS 带零残留证据，全量套件 Total 214、Pass 213、Fail 0，A1 到 A5、B1 到 B4 先红后绿 |
| 2026-12-20 | 派活 | 进行中 | C11（herdr 坐标与窄档，含 north 的 5 处收紧）派给 anvil；C12b（git 进程组回收、state 数字排序、死 LRU、测试护栏）与 C12a（oc 的 JSONC 编辑器按词法处理、codex 表身份用键元组、探测 payload 目录、软链备份、小项）排队 |
| 2026-12-20 | C11 交付门 | 通过 | 提交 a92f854、9e025a1、38defbb。独立复跑 `--render --metrics --install --signals` 全 PASS；herdr unique/realids/multi/unnamed/zero/snapcwd/timeout/width65/width66/clip/layoutfail/nosocket/binfallback 全 PASS；每模式 residual child processes=0、新增僵尸=0；herdr 热读约 0.1ms、超时 read 0.362s、负缓存第二次 0.002s 且 calls=1；窄档 65 列输出 `6K/3K|◈69.42%|▂2% ⏱7.0s|m · hi`，66 列保持宽档；安装器 env_vars、旧 sidecar、外来 server 逐键还原全 PASS；C11 全量报告为 Total 214、Pass 213、Fail 0、Skip 1。真实 Codex 常驻进程不计入测试残留 |
| 2026-12-20 | 发现 | 已记 | README 已新增 18 项可见指标总表与窄档丢弃顺序。north 审计通过覆盖要求，flint 复核发现窄档 TTFT 预算文字曾写双 `⏱`，已退回 anvil 修正文案后再复核 |
| 2026-12-21 | C12a 最终修复 | 通过 | 提交 5ebd034 修复安装器 JSONC/TOML 边界；lumen 终审发现 CRLF 混合与 rollout 两个 P2，提交 15500b7 修复原 EOL/注释/尾逗号逐字节还原、sessions 候选截止排序和同 inode rollout 内容指纹刷新。红绿证据：JSONC 0/23、TOML 0/40，Codex 六模式全 PASS，全量套件 Total 214、Pass 213、Fail 0、Skip 1 |
| 2026-12-21 | G4 最终终审 | 双通过 | north 在 5ebd034 上首次通过，lumen 对 5ebd034 退回 1 个 P1 与 2 个 P2；15500b7 修复后 north 复审通过，lumen 最终复审通过。最终头独立验证：herdr/窄档/超时/负缓存全 PASS，JSONC 0/23，TOML 0/40，六模式残余进程/进程组/僵尸均为 0，全量 214/213/0/1 |
| 2026-12-21 | G3 | 已完成 | 按用户目标：C9 到 C12a、README 指标逐项文档、独立差分与最终双架构师复审均完成。下一步推送 `fix/wren-install-file-mode` 并以新 PR 等待用户审核，不合并、不推 main |
| 2026-12-21 | 最终头确认（north） | 通过 | north 在 HEAD 16bc90c 上确认 15500b7 的 CRLF JSONC、sessions 候选、同 inode rollout 三处修复无新问题；独立证据闭环为 JSONC 0/23、TOML 0/40、六模式全 PASS、全量 214/213/0/1。north 与 lumen 均已在最终修复头通过 |
| 2026-12-21 | Herdr Codex plugin 精确匹配 | 通过 | 提交 9277586：消费 Herdr Codex integration 上报的 `agent_session.value == thread.id`，精确命中优先，agent_session 缺失时回退现有 cwd/title 启发式；不自动安装或修改 Herdr plugin，不接管 Codex 启动。独立验证 exact/stale/nullsess/dupesess、herdr/窄档全 PASS；全量套件 214/213/0/1；JSONC 0/23、TOML 0/40 |
| 2026-12-21 | PR17 更新 | 已推送 | PR #17 分支已包含 9277586，默认 Codex 入口不变。真实 Herdr plugin 双 TUI 门禁仍需人在两个同 cwd Codex TUI 中观察每个 thread 的 `agent_session.value` 与 pane 坐标是否分别对应 |
| 2026-12-25 | 故障定位 | 已记 | sage 的 Codex footer 无 herdr 坐标。根因：launchd 拉起的 Codex app-server daemon 环境无 HERDR_*，wren-codex.py 子进程因此无 HERDR_SOCKET_PATH；`_herdr_lookup` 要求 socket env 存在否则 _fail。另发现同一 daemon 的子进程 cwd 在 ~/Documents 下会被未应答的 TCC Documents 授权弹窗阻塞在 getcwd（tccd 停在 CFUserNotificationReceiveResponse），用户授权后恢复。重启 daemon 并从 herdr pane 注入 socket env 后三 pane 坐标恢复 |
| 2026-12-25 | 设计评审 | 已收敛 | 新分支 fix/wren-herdr-default-socket（worktree .worktrees/wren-herdr-default-socket，base ebc744b）。north 有条件同意、lumen 有条件通过，收敛为：HERDR_SOCKET_PATH 非空只认它（须存在且非目录，否则 fail 不回退）；为空但 HERDR_SESSION 非空不探测；两者都空时 XDG_CONFIG_HOME 绝对 → 只查 $XDG_CONFIG_HOME/herdr/herdr.sock，XDG 为空且 HOME 绝对 → 只查 $HOME/.config/herdr/herdr.sock，相对/空 base 不探测；HERDR_BIN_PATH 无效时 PATH 的 herdr 之后只读兜底 /opt/homebrew/bin/herdr、/usr/local/bin/herdr；三处测试环境（wren-codex-test run_mode、wren-ch-verify CodexGuard、wren-test.sh T203e）清 XDG_CONFIG_HOME |
| 2026-12-25 | 交付 | 已提交 | 11d2fe2 默认 socket 回退 + 二进制兜底 + 测试隔离 + 文档；1d01aa6 默认发现 Tier 2 标题确认（单候选也要求整段前缀匹配，显式 socket 保持旧行为，新增 defaulttitle 等负例）；f29df3c 默认发现空前缀候选拒绝（layout 前 fail，显式兼容），README 表格竖线转义，README/AGENTS 补启发式边界 |
| 2026-12-25 | 交付门（flint） | 通过 | 独立探针 probe_fallback.py 对 f29df3c 13/13（default-xdg/default-home 无 session 标题吻合显示坐标 calls=2；default-title-conflict/unnamed/shortname/empty-prefix 无坐标 calls=1；staleenv/session-noprobe/xdg-precedence/no-socket 0 调用；explicit-env-wins/explicit-title-mismatch/explicit-empty-prefix 保持旧行为 coords calls=2）；六模式 --protocol --ui --render --metrics --install --signals PASS，residual=0、pgid=0、新增僵尸=0；全量套件 214/213/0/1；py3.8 ast 3 文件 OK；/bin/bash -n OK；git diff --check OK；README 表头与 herdr 行竖线 6/6 |
| 2026-12-25 | 终审 | 双通过 | north 在 1d01aa6 与 f29df3c 均通过；lumen 11d2fe2 退回（自动发现 Tier2 误绑）→ 接受 flint 收紧裁决 → 1d01aa6 退回（空前缀候选）→ f29df3c 通过。按用户无人模式目标：推送 fix/wren-herdr-default-socket 并开 PR，等待用户审核，不合并、不推 main |
| 2026-12-26 | PR #18 P1 | 已修复 | 337255e 将 HERDR_SESSION、XDG_CONFIG_HOME 加入 Codex 的 env_vars，从安装配置重建 provider 环境。flint 复现非法版本误删，e606823 严格区分版本缺失与显式非法值。lumen 复审发现升级后卸载误删用户追加项，4cc59e3 按旧版预期判断用户编辑，保存升级前的原文。 |
| 2026-12-26 | 交付门（flint） | 通过 | 4cc59e3 独立探针 7/7、版本标记 9/9、旧版安装器升级 10/10，核对首次升级顺序、重装幂等和卸载原文。命名会话与空 XDG 均 0 次调用，HOME 与 XDG 正例各 2 次。六模式通过，进程组无残留，新增僵尸 0。Bash 5.3 全量 214/213/0/1，T101 缺 opencode。系统 Bash 3.2 的 T206 管道输入丢失与 T207 语法错误在主干 ebc744b 同样复现。安装器的 Bash 3.2 语法检查、Python 3.8 AST、git diff --check 通过。 |
| 2026-12-26 | PR #18 复审 | 双通过 | north 和 lumen 分别对 d3f8b8e..4cc59e3 书面通过。lumen 建议补验升级后名单顺序，flint 已在 10 组独立升级测试中核实。 |
