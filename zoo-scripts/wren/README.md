# wren 细节

主 README 只留使用方法，本文收口径、原理与完整清单。

## 可见指标逐项说明

下表按 footer 字段逐项列出：所在行、格式与计算公式、缺失/异常时的隐藏或回退，以及六宿主的数据源差异。CH 与 ctx% 的完整有效请求筛选规则见下方专节；codex 的 herdr 与宽度细节见 codex 小节。所有文本字段先经控制字符/bidi 净化并压成单行；非法数字（非有限、负数、错误类型）一律按缺失处理。

| 指标 | 所在行 | 格式 / 计算公式 | 隐藏与回退 | 六宿主数据源差异 |
|------|--------|------------------|------------|------------------|
| cwd | 行1 首段 | 家目录前缀（`cwd == home` 或以 `home + "/"` 开头）折成 `~`；按显示格预算折叠：cc/qc/agy/pi/oc 为 `头2尾2 → 头1尾2 → 尾2 → 尾1 → 末级字符截断`（`…/` 省略中间段），codex 由 `_fit_line` 按字段优先级从尾部裁剪。 | 空/缺失按宿主回退链；仍无则退化（cc 回退 `os.getcwd()`，codex 返回最小两行树）。codex 快照 cwd 存在但 realpath 与 provider 进程 cwd 不符时只隐藏 herdr 坐标，cwd 仍显示。 | cc：stdin `cwd` → `os.getcwd()`；qc：`workspace.current_dir` → `cwd`；agy：`workspace.current_dir` → `cwd` → `os.getcwd()`；pi：`process.cwd()`；oc：`api.state.path.directory`；codex：快照 `thread.workspace.cwd` → SQLite `threads.cwd`。 |
| branch | 行1 cwd 后 `\|` 段 | 紫色分支名；`git status --porcelain=v2 --branch` 的 `# branch.head`；cc/qc/agy/pi/oc 按 24→20→16→12→8→4 六档折叠（24 档为头 8 + `…` + 尾 15；低档头尾约三七开），codex 不折叠，整段作为 git 字段按优先级裁剪。 | 非 git 目录、git 不可用、detached HEAD（`(detached)` 或以 `(` 开头）→ 分支隐藏；ab 与脏树计数仍照常显示。 | 六宿主都跑同一条 porcelain v2 解析；cc/qc/agy 每次渲染执行（agy 有扫描/墙钟约束），pi/oc 每 15 秒轮询，codex 按 cwd 缓存 7 秒（空闲 300 秒后改 60 秒，子进程 ≤0.8 秒）。 |
| ahead/behind | 行1 分支后空格 | 取 `# branch.ab +a -b`，去掉正负号显示 `↑a↓b`（含前导空格）；无上游/无该行则整段为空。 | 无 ab 行隐藏；cc/qc/agy/pi 行1 溢出时最先让位，oc 在级联后段才丢，codex 随 git 字段一起被裁剪。 | 同 branch 的 porcelain v2 来源与刷新频率（pi/oc 15 秒，codex 7 秒缓存 + 空闲退避）。 |
| +增 / ~删 / ✱改 | 行1 git 段末 | `? ` 未跟踪计 `+`；porcelain v2 `1/2/u` 行按 XY：`A` 计 `+`，含 `D` 计 `~`，其余计 `✱`；绿 `+n`、红 `~n`、黄 `✱n`，空格分隔，计数为 0 的项隐藏。 | 非 git 目录无此段；为 0 不显示。cc/qc/agy/pi 视为铁律永不主动丢弃（仅物理极限兜底先丢 dmg）；oc 行1 级联在 cwd/时长之后丢 counts；codex 属 git 字段，溢出时随字段裁剪。 | 同 branch 的 porcelain v2 来源；oc/pi 15 秒轮询，codex 7 秒缓存（空闲退避）。 |
| herdr 坐标 | 行1 git 后 `\|` 段 | 其它宿主读 `HERDR_WORKSPACE_ID` / `HERDR_TAB_ID` / `HERDR_PANE_ID`，任一非空即显示：`workspace_id:tab末段:pane末段`（`:` 切最后一段，空段省略）。codex 不读 `HERDR_*_ID`，而是查 herdr：`agent list` + `pane layout` 共享 0.25 秒预算（每步 ≤0.2 秒）；Tier 1 精确匹配 `agent_session.value == thread_id`（Herdr Codex integration hook 上报，全局唯一且 cwd/foreground_cwd realpath 匹配 wren cwd 与快照 cwd），Tier 2 回退 cwd/标题整段匹配且拒绝绑定到其它 thread id 的候选（默认发现的 socket 下 Tier 2 连单候选也要求标题确认：`terminal_title_stripped` 含 `" \| "` 且前缀整段等于 thread name，长度 ≥3；显式 `HERDR_SOCKET_PATH` 保持旧行为，单候选可直接接受）；结果归一化为 `workspace_id:tab末段:pane末段`（真实 ID 如 `wC:t1` / `wC:p5` 显示 `wC:t1:p5`）。 | 其它宿主三个 env 全空隐藏；cc/qc/agy/pi 永不丢（oc 级联后段丢，codex 行1 优先级 40 先于 git 被裁）。codex socket 解析：`HERDR_SOCKET_PATH` 非空时只认它，必须存在且不是目录，缺失/为目录直接失败不回退；为空但 `HERDR_SESSION` 非空时不探测默认 socket；两者都为空时才按默认规则（`XDG_CONFIG_HOME` 非空且绝对 → 只查 `$XDG_CONFIG_HOME/herdr/herdr.sock`，否则 XDG 为空且 `HOME` 非空绝对 → 只查 `$HOME/.config/herdr/herdr.sock`；base 空/相对不探测，XDG 缺 socket 不回落 HOME），无可用 socket → 零子进程、无坐标；`HERDR_BIN_PATH` 无效时回退 PATH 上的 `herdr`，再依次只读尝试 `/opt/homebrew/bin/herdr`、`/usr/local/bin/herdr`；超时/非零/非法 JSON → 无坐标 + 5 秒负缓存；多个候选声称同一 thread_id、候选 session 指向其它 thread、候选不唯一/标题不满足整段匹配/快照 cwd 不符/零候选 → 隐藏；正缓存 5 秒（key 为 wren cwd + thread.id + thread.name）；无 herdr 或 layout 失败时无宽度、走宽档。 | cc/pi/qc/agy/oc：env 变量直读（`any(...)`）；codex：herdr `agent list` / `pane layout` 查询（详见 codex 小节；推荐前置 `herdr integration install codex`，诊断 `herdr integration status`，无 plugin 回退启发式）。 |
| 宿主 badge | 行1 尾 | 灰色 `cc` / `pi` / `qc` / `oc` / `agy` / `codex`；codex 宽档为 `codex · 时长`（时长有值时），窄档只留 `codex`。 | cc/qc/agy/pi 两遍拼接 + rescue 保证 badge 不丢（物理极限至少留 ` \| xx`）；oc 级联始终保留 badge；codex 标记 `required`，最后才可能被物理裁剪。 | 固定字面量，由各 payload 写入；codex 行1 使用 UI tree 的 `status-path` 颜色 token（行2 为 `status-model`）。 |
| 时长 | 行1 尾（badge 后 `·`；oc 同组 `oc · 时长`） | `fmt_duration`：`<1h` 显示 `Nm`，`≥1h` 显示 `NhMm`，`h>99` 钳为 `99h+`；行1 预算按 9 格上界（`· 99h59m`）预留。 | 负值/缺失/非有限隐藏；窄档 cc/pi/qc/agy/codex 一律不渲染；oc 行1 级联中可被丢弃；codex 窄档省略。 | cc：`cost.total_duration_ms` → transcript 首条时间戳；pi：扩展装载起 wall-clock；qc：transcript 首条时间戳 → now；agy：transcript 首条 `created_at` → now；oc：`session.time.created` → now（home 无会话隐藏）；codex：SQLite `created_at_ms` → 首条 `session_meta` 时间戳 → now。 |
| ↑in | 行2 首段（宽档） | 宽档 `↑{fmt(in)}`；窄档并入 `in/out` 无箭头（如 `12K/3K`）。`fmt`：`<1000` 原值；`<1M` 四舍五入到 `K`（`999_500..999_999` 守卫显示 `1.0M`）；`≥1M` 整百万显示 `{n}M`，否则一位小数。 | 无有效累计/快照时按各宿主回退；codex 仅在既无快照 `usage.total` 又无 rollout 累计时隐藏该段，其余宿主显示 `0`。 | cc：transcript 累计 `input_tokens`（同一 `message.id` 去重）；pi：会话 `usage.input` 累计；qc：transcript 累计（原生 `total_input_tokens` 不是会话累计）；agy：transcript `input_tokens` 累计，无 transcript 回退 payload `total_input_tokens`；oc：`session.tokens.input`；codex：gross input，`usage.total.other_input_tokens` 或 `total_input - cached - cache_write`（缺失时），再回退 rollout 累计。 |
| ↓out | 行2 首段（宽档） | 宽档 `↓{fmt(out)}`；窄档并入 `in/out`。`fmt` 同 ↑in。 | 同 ↑in；codex 无数据时隐藏。 | cc：transcript 累计 `output_tokens`（message.id 去重）；pi：会话 `usage.output` 累计；qc：transcript 累计；agy：transcript `output_tokens` 累计，回退 payload `total_output_tokens`；oc：`session.tokens.output`；codex：快照 `usage.total.output_tokens` → rollout 累计 output。 |
| R | 行2 账本段首（宽档） | 宽档 `R{fmt(cache_read)}`，`fmt` 同 ↑in；窄档不渲染。 | 无 usage/rollout 时 codex 隐藏；其余宿主无缓存活动也显示 `R0`；窄档 cc/pi/qc/agy/codex 隐藏；oc 始终宽档显示且不被行2 梯子主动丢（硬截断兜底）。 | cc：transcript 累计 `cache_read_input_tokens`；pi：累计 `usage.cacheRead`；qc：transcript 累计 cache_read；agy：累计 `cache_read_tokens`；oc：`session.tokens.cacheRead`；codex：快照 `usage.total.cache_read_input_tokens` → rollout 累计 cached。 |
| CH | 行2 账本段 | 宽档 `CH%.2f%%`；窄档 `◈%.2f%%`；公式与有效请求筛选见「缓存命中率（CH）口径」：cc/agy/pi/oc 为 `cache_read / (input + cache_read + cache_creation)`，qc 为 `cache_read / input_tokens`，codex 为 `cached_input_tokens / input_tokens`；结果钳 `[0,100]`，两位小数半偶舍入。 | 会话从未有缓存活动或无有效请求 → 隐藏；有活动且末次 cache_read=0 → `CH0.00%`；窄档保留两位小数；宽档梯子中 cc/qc/pi/agy 可丢 CH（codex 优先级 75、oc 梯子可丢）。 | cc：原生 `current_usage`（`native_prompt>0` 覆盖）→ transcript 末次有效请求；pi：末次有效 assistant（跳过 prompt 0/aborted/error）；qc：`used_percentage` 之外的最近有效请求（`input_tokens>0`）；agy：`current_usage` 优先，跳过全零；oc：末条 `in+cr+cw>0` 的 assistant；codex：最新有效 `last_token_usage`（跳过非法、`input==0`、`input<cached+write`），`token_count` 与 `token_usage_record` 同语义取最新。 |
| CPn | 行2 账本段 | 宽档 `CP{n}`（灰色）；窄档不渲染。 | `n==0` 隐藏；agy transcript 无压缩标记恒隐藏；窄档 cc/pi/qc/agy/codex 隐藏；宽档 cc/qc/pi 梯子最后丢 CP，codex 优先级 50 先于 R/TTFT/CH 被裁，oc 梯子可丢。 | cc：`system/compact_boundary`（排除 sidechain）；qc：transcript 压缩边界；pi：branch 中 `type=="compaction"` 条目；agy：无标记恒 0；oc：`part.type=="compaction"`（15 秒轮询）；codex：rollout 顶层 `compacted` 事件计数。 |
| ctx% | 行2 状态组首段 | 宽档 `{pct}%/{window}`（两位小数；pi 压缩后未知显示 `?`，oc 未知显示 `?/win`）；窄档为四分位图标 + 整数百分比：`▂<25%`、`▄<50%`、`▆<75%`、`█≥75%`（整数按半偶/显示值量化）。计算优先级与钳 `[0,100]` 见「上下文占用（ctx%）口径」。 | 无有效请求/占用时隐藏；窗口缺失规则见 window 行（cc/qc 猜 1M/200K，agy 只显示百分比不猜窗口，pi 取宿主窗口，oc 整段隐藏，codex 隐藏不猜 200K）；codex `postTokens==0` 合法显示 `0.00%/win`。窄档图标与颜色解耦（cc/pi/qc/agy/oc 颜色仍按绿 ≤70、黄 70–90、红 >90；codex 仅两行整体颜色 token）。 | cc：`current_usage` 三项 → `postTokens` → transcript 末次有效请求；qc：`total_input_tokens` → `postTokens` → transcript 末次 → `used_percentage`（整数不补零）；agy：`current_usage` → transcript 末次 → `used_percentage`；pi：`ctx.getContextUsage()`（含 output，压缩后 `?`）；oc：末条 `output>0` assistant 的 `input+output+reasoning+cache.read+cache.write` ÷ `limit.context`；codex：末次有效 `last_token_usage.input_tokens ÷ 窗口` → `postTokens` → 快照 `used_tokens/context_window_size` → `used_percentage`。 |
| context window | 行2 ctx% 段 `/` 后 | `fmt(win)` 同 token 格式（如 `200K`、`1M`）；窄档不显示窗口，只保留图标+整数百分比。 | 窗口缺失：cc/qc 按模型名猜 1M/200K；agy 省略 `/win` 只显示百分比；pi 取 `ctxUsage.contextWindow` 回退 `model.contextWindow`（通常有值）；oc 窗口为 0 时整个 ctx 段隐藏；codex 窗口缺失隐藏 ctx%，不猜 200K。 | cc/qc：`context_window.context_window_size` 有效正数，否则模型名启发式；agy：`context_window.context_window_size` 有效正数，否则 0（不猜）；pi：`ctx.getContextUsage().contextWindow` → `model.contextWindow`；oc：`api.state.provider[].models[].limit.context`；codex：rollout `token_count.model_context_window` → `task_started.model_context_window` → 快照 `context_window_size`。 |
| TTFT | 行2 状态组（ctx 后空格） | 宽档 `TTFT ` 前缀，窄档 `⏱` 前缀；`fmt_ttft` 四档：`<10s` 一位小数 `x.xs`；`≥10s` 整数秒（`(ms+500)//1000` 四舍五入）；`≥60s` `NmSSs`；`≥1h` `NhMMm`；`>99h` 钳 `99h+`。预算上界：宽档 `TTFT 99m59s`（11 格），窄档 `⏱99m59s`（实际只加一个 `⏱`，预算按 8 格计：`⏱` 在 iOS 按双格防御）。 | 无有效配对/事件时隐藏；窄档 cc/pi/qc/agy 永不丢（codex 窄档 stat 优先级 110 最后才裁）；宽档 cc/qc/pi 梯子最先丢 TTFT，agy 在 cost 后丢 TTFT，codex 优先级 70 在 cost/CP/R 后丢，oc 梯子最先丢 TTFT。 | cc：transcript 真 user（排除 tool_result）→ 首条 assistant（含 thinking），一轮配对一次，轮中保留上一轮；qc：transcript 同式配对，`ttft_ms` 存量制；agy：`USER_INPUT`（USER_EXPLICIT）→ 首条 `PLANNER_RESPONSE`，`created_at` 秒级精度（量化到 1s）；pi：事件流 `turn_start` → 首个 `message_update`（内存态，重载后下一轮才有值）；oc：`min(part.time.start) − assistant.time.created`，轮中保留上一轮；codex：最新完成 turn 的 `task_complete.time_to_first_token_ms`，活动 turn 沿用上一完成 turn，切 thread 清空。 |
| 模型名 | 行2 身份组 | 粉色；窄档去掉 `[1m]` 后缀（cc/pi/qc/agy/codex）。 | 缺失/空：cc 回退 `?`，qc/pi 回退 `no-model`，codex 回退 SQLite model（仍无则最小树），oc 默认空串不渲染（宿主同一行已显示模型·variant）。窄档身份组在 cc/pi/qc/agy 永不丢；codex 优先级 100 靠后。 | cc：`model.display_name` → `id`，取 `/` 后末段；qc：`model.display_name` → `model_id`，去 `/` 前缀与 `" Model"` 后缀；agy：`model.display_name` → `id`；pi：`ctx.model.name` → `id`，取 `/` 后末段；oc：`provider.models[modelID].name` → `modelID`（默认传空不渲染）；codex：快照 `thread.model.display_name/id/provider` → SQLite model。 |
| 思考等级 | 行2 身份组（模型后 ` · `） | 青色；宽档原样；窄档 `_THINK_SHORT`：`xhigh→xh`、`high→hi`、`medium→med`、`low→low`、`max→max`，未知值原样。 | 缺失/空隐藏；oc 默认空串不渲染（宿主 prompt 行已有 variant）；窄档 cc/pi/qc/agy 不丢，codex 随身份组（优先级 100）；宽档可随身份组被梯子/裁剪处理。 | cc：stdin `effort.level` → transcript `effort`；qc：`model.preferences[id].reasoning.effort` → 顶层字段 → transcript `runtime-config`；agy：`model.effort`；pi：`ctx.thinkingLevel`；oc：默认空串（适配层传空）；codex：`thread.model.reasoning_level` → `thread.reasoning_level` → SQLite `reasoning_effort`。 |
| cost | 行2 尾段 | 中性色；`$x.xx`，`(0, 0.005)` 显示 `<$0.01`；agy 可带 `~`（estimated）与 ` \| sub:$x`（`subagent_usd>0`）。 | 缺失/非有限/负值隐藏；cc/qc/pi/oc 不显示 cost；窄档 agy 与 codex 保留（两者溢出时都先丢 cost：agy `cost→CH`，codex 优先级 30 最低）。 | agy：`cost.total_usd` → `total_cost_usd`，`estimated` 加 `~`，`subagent_usd>0` 追加 `sub:`；codex：快照 `thread.usage.cost.total_cost_usd`；cc/qc/pi/oc：无 cost 段。 |

颜色说明：cc/pi/qc/agy/oc 按 Dracula 色板逐段着色（见文末「Dracula 主题」）；codex 的 MCP UI tree 只给两行整体颜色 token（行1 `status-path`、行2 `status-model`），不逐段上色。

### 窄档格式与宽/窄丢弃顺序

**触发与预算**：终端宽 `≥66` 渲染宽档，`≤65` 渲染窄档。cc 用 `COLUMNS`（缺省 80）判档，窄档预算按 `width−5`（宿主左缩进/尾部留白）；pi 由 `render(width)` 传入，窄档 `max(4, width−5)`；qc 用 `COLUMNS → 控制终端（ctermid）→ 80`，但窄档默认关，只有 `WREN_QC_NARROW=1` 才启用（预算同样 `width−5`）；agy 用 `COLUMNS → 控制终端 → payload.terminal_width → 80`，窄档预算 `width−5`；codex 由 herdr `pane layout` 的 `rect.width` 判档，单行上限 `min(120, width−2)`（`CODEX_FOOTER_MARGIN_CELLS=2`），无 herdr/无宽度时保持宽档与 120 格；oc 没有窄档（始终宽档，但行1/行2 各有独立预算：行1 = 容器宽 − 宿主右半 usage/快捷键，行2 = 容器宽；home 路由行1 宽度为 `prompt.max_width`，默认 75）。

**窄档行2 格式**（cc/pi/qc/agy/codex 同构；oc 无窄档）：

- 分隔符 `|` 不带空格；首段 `in/out` 无箭头（`fmt(in)/fmt(out)`，如 `12K/3K`；方向靠位置约定，前 in 后 out）。
- `◈` + CH 两位小数（`◈57.14%`）；`▂▄▆█` 四分位图标 + 整数 ctx%（`▂<25`、`▄<50`、`▆<75`、`█≥75`，如 `▂8%`）；`⏱` + TTFT 去掉 `TTFT ` 前缀（如 `⏱6.6s`）；ctx 与 TTFT 之间保留一个空格。
- 身份组：模型名去掉 `[1m]` 后缀，思考等级按 `_THINK_SHORT` 缩写（`xhigh→xh`、`high→hi`、`medium→med`、`low→low`、`max→max`，未知原样），仍用 ` · ` 连接；agy/codex 窄档保留 cost（`$1.84` 或 `~$1.84`）。
- 窄档隐藏：`R`、`CPn`、时长、精确 ctx% 与窗口；agy 本就无 CPn；行1 的时长在窄档一律不渲染（badge 只留宿主名）。
- 行2 丢弃顺序（溢出时）：cc/qc/pi 窄档 `CP → CH`（CP 本就不进段表，TTFT 为铁律永不丢，身份组不丢）；agy 窄档 `cost → CH`（TTFT 不丢，无 CP）；codex 窄档按字段优先级从低到高裁剪：`cost(30) → ch(75) → tokens(80) → model(100) → stat(ctx+TTFT)(110)`（每段从尾部裁剪，裁空即移除）。

**宽档与行1 丢弃/让位顺序**：

- cc/qc/agy/pi 行1 同一套穷举梯子：先丢 ahead/behind，再按 `24→20→16→12→8→4` 折叠分支，再丢时长（宽档；窄档本就不显示），再按 `16→8→4` 折叠 cwd（`头2尾2 → 头1尾2 → 尾2 → 尾1 → 末级字符截断`）；脏树计数、herdr 坐标与宿主 badge 为铁律，只在物理极限区依次丢 dmg、整段 git，badge 两遍拼接 + rescue 保底。
- 宽档行2 丢弃梯子：cc/qc/pi `TTFT → CH → CP`；agy `cost → TTFT → CH`；codex 按 `_fit_line` 优先级从低到高裁剪：`cost(30) → cp(50) → r(60) → ttft(70) → ch(75) → tokens(80) → ctx(85) → model(100)`；oc 先尝试把 ctx% 换成短形（丢窗口，如 `16%`），仍不够再 `TTFT → CH → CP → ctx%`（R、tokens、模型不丢）。
- oc 行1 级联（无窄档，受双预算约束）：分支 `24→20→16→12→8→4→0` 折叠 → 丢 cwd → 丢时长 → 丢脏树计数 → 丢 ahead/behind → 丢 herdr（badge 始终保留）；行1 出口再按显示格硬截断兜底。codex 行1 由 `_fit_line` 处理：字段优先级 `herdr(40) → git(60) → cwd(90) → badge(required)`（从低到高裁剪，badge 最后）。
- 出口兜底：所有宿主最终按显示格硬截断（cc/qc/agy/pi/oc 的 `truncate_display`/`truncateToWidth`/`truncateSegments`；codex `_fit_line` 后仍满足 `_enforce_limits` 的 64 KiB/16 KiB/256 节点/深度 16 上限）。

**六宿主窄档矩阵**：

| 宿主 | 窄档 | 宽度来源 | 窄档要点 |
|------|------|----------|----------|
| cc | 是（≤65） | `COLUMNS`（缺省 80） | 预算 `width−5`；行2 `CP→CH` 丢弃，TTFT 铁律；行1 铁律 badge/herdr/dmg |
| pi | 是（≤65） | `render(width)` | 预算 `max(4, width−5)`；同 cc 窄档格式与丢弃序 |
| qc | 仅 `WREN_QC_NARROW=1` 且 ≤65 | `COLUMNS → ctermid → 80` | 预算 `width−5`；同 cc 窄档格式与丢弃序 |
| agy | 是（≤65） | `COLUMNS → ctermid → terminal_width → 80` | 预算 `width−5`；行2 `cost→CH`，无 CP；窗口未知只显百分比 |
| oc | 否（始终宽档） | 行1 容器宽 − 宿主右半；行2 容器宽 | 行2 溢出先短形 `16%`，再 `TTFT→CH→CP→ctx%`；行1 级联丢段；模型/思考默认不渲染 |
| codex | 是（≤65，需 herdr 宽度） | herdr `pane layout` 的 `rect.width` | 预算 `min(120, width−2)`；无 herdr/无宽度走宽档；行2 字段裁剪序见上，行1 badge `codex`（无时长） |

## 宿主差异（cc / pi / qc / oc / agy / codex）

cc / pi / qc / oc / agy 的 payload 共享段格式、折叠规则与色板，codex 另以 MCP UI tree 输出（各侧差异拆到下方小节）。剩下几处差异来自宿主本身
（statusline、MCP provider 与 TUI footer 拿数据的路子不同），oc 还多一层形态差异（外部命令 vs 进程内 TUI 插件）：

| 位置 | `wren-cc.py`（Claude Code） | `wren-pi.ts`（pi） | `wren-oc.tsx`（opencode） |
|------|------|------|------|
| 接入形态 | 宿主调外部命令（stdin JSON → stdout 文本） | 宿主加载 TS 扩展，进程内渲染 | 宿主加载 TUI 插件模块，进程内 OpenTUI/Solid JSX |
| 时长 | `cost.total_duration_ms` | footer 装载起的 wall-clock | session 创建时刻 → now（同 qc 的会话年龄口径） |
| TTFT（首片延迟） | transcript 配对：真 user → 首条 assistant（排除 tool_result 回填） | 事件流：`turn_start` → 首个 `message_update`（内存态，扩展重载后下一轮才有值） | 推导：`min(part.time.start) − assistant.time.created`，轮中未落片时读上一轮存量 |
| ctx% | 按 `input + cache_read + cache_creation` 自算（与 CC 官方 `used_percentage` 同式）；payload 缺窗口时按模型名里有没有 `[1m]` 猜 1M 或 200K（猜的值）；`current_usage` 描述的是上一次请求，不含最后一次回复与其后的工具结果 | 取 `ctx.getContextUsage()`（pi 的定义含 output，压缩后显示 `?`） | 最近一条 assistant 的 `tokens.total` ÷ provider 的 `limit.context` |
| CH 数据源 | 最近一次**有效**请求；原生 `current_usage` 仅在 `native_prompt > 0` 时覆盖 transcript | 最近一次有效 assistant（跳过 prompt 0 / `aborted` / `error`） | 最近一次有效 assistant 的 `last*`（D4；不再用会话累计） |
| 宽度来源 | `COLUMNS` 有则用、无则兜底 80；窄档默认开（≤65 时预算收 5 格） | `render(宽度)` 由宿主传入；同款窄档（图标短形 + 丢序同构） | `api.renderer.width`（且逐段自截，宿主 `truncate` 仅兜底）；无窄档（opencode v2 将出，裁定不做） |

**扫描预算**：读 transcript 的 cc / qc / agy 都有单帧扫描预算——cc 与 qc 默认 0.3s，agy 默认 1.0s。
到点即停，把已读到的完整行 offset 落盘，下一帧从断点续扫；冷扫大 transcript 会分多帧收敛，
收敛之前累计值与 `last_*` 是断点处的值（裁定接受）。pi / oc 是进程内插件，没有 transcript 冷扫路径。

宽度分档：终端宽 ≥66 渲染宽档，≤65 渲染窄档（cc/pi/agy/codex；qc 需 `WREN_QC_NARROW=1` 才开，oc 无窄档；codex 宽度来自 herdr `pane layout`，无 herdr 时走宽档）。
56–65 列进窄档后 CH 与 TTFT 常显（见主 README）。

`ccstatusline` 用的是另一个口径 `read / (read + creation)`，只看缓存内部转换率、分母不含 input，
属定义差异不是对错；wren 取「末次有效请求的 cache_read ÷ 总输入」，完整规则见下节。

### 缓存命中率（CH）口径（六宿主统一）

CH 描述**最近一次有效请求**的缓存效率，不是会话累计：

- cc / agy / pi / oc：`CH = cache_read / (input + cache_read + cache_creation)`；
- qc：qoder 的 `usage.input_tokens` **已含缓存**，分母就是它：`CH = cache_read / input_tokens`。
- codex：`input_tokens` 是含 cached 与 cache_write 的总输入，`CH = cached_input_tokens / input_tokens`；`↑in` 取 `other_input_tokens`，缺失时按 gross 减 cached 与 write。

**有效请求**（从最新往回找第一条满足条件的 assistant）：

- cc：跳过 `isSidechain`、`model == "<synthetic>"`、`isApiErrorMessage`、`isUnmetered`、`input + cache_read + cache_creation == 0` 的条目；
- qc：跳过 `input_tokens == 0`；
- agy：跳过 `input_tokens + cache_read_tokens == 0`；
- pi：跳过 prompt 为 0 或 `stopReason` 为 `aborted` / `error` 的条目；
- oc：跳过 `input + cache_read + cache_creation == 0` 的条目。
- codex：跳过非数字、负数、`input_tokens == 0` 或 `input_tokens < cached + cache_write` 的记录；`token_count` 与 `token_usage_record` 并存时按同一语义只取最新记录，不相加。

cc 与 agy 的原生 `current_usage` 只在 `native_prompt > 0` 时覆盖 transcript。

**cc 累计去重**：`↑in` / `↓out` / `R` 仍是 transcript 累计，但同一 `message.id` 的重复行
（流式重发、重试）只计一次——缓存里保留最近 64 条 id 的增量，按差值替换；无 `message.id`
的条目照常累计（`schema_ver = 2`）。

**显示规则（缓存未命中）**：有有效请求、且本会话出现过缓存活动（任一 cache_read / cache_creation > 0）时显示；
此时若该次请求的 `cache_read == 0`，显示 `CH0.00%`；没有有效请求、或会话从未有缓存活动，则整段隐藏。
**结果钳到 [0, 100]**，两位小数（半偶舍入）。

可复跑对拍器：`python3 .test_scripts/wren-ch-verify.py --fixtures`（离线夹具，覆盖六宿主与边界场景）、
`--live`（只读扫描本机 cc/qc/agy/pi/codex 真实会话；oc 无本机会话时打印 SKIP）、`--case <名字>`（按场景名过滤夹具）。
ctx% 的场景以 `ctx-` 开头（如 `ctx-qc-exact`、`ctx-agy-usage`），`--live` 也会输出各宿主的 ctx% 行。

### 上下文占用（ctx%）口径

cc、qc、agy 的 ctx% 是**最近一次有效请求的 prompt token 数 ÷ 窗口大小**，两位小数，
**统一钳到 [0, 100]**（D10：宿主把窗口报小或缺失时，超过窗口也只显示 `100.00%/窗口`，
与 Claude Code 宿主自身的 `used_percentage` 一致）；
压缩后到下一次请求前用 `postTokens`；同一行里与 CH 取同一次请求。
pi 与 oc 沿用各自宿主的口径（都含 output；pi 压缩后到下一次回复前显示 `?`）。

- **cc**：`current_usage` 三项之和 → `postTokens` → transcript 末次有效请求。payload 缺窗口时按模型名里有没有 `[1m]` 猜 1M 或 200K（猜的值）。
- **qc**：`total_input_tokens`（精确值）→ `postTokens` → transcript 末次有效请求 → `used_percentage` 兜底。兜底值是 JSON 整数时不补零（如 `23%/1M`），浮点保留两位小数。qoder 的 `used_percentage` 是 `Math.round` 取整后的整数，`total_input_tokens` 才是精确值。
- **agy**：`current_usage` 三项之和 → transcript 末次有效请求 → `used_percentage` 兜底；窗口未知时只显示百分比、不猜窗口。agy 的 `total_input_tokens` 是宿主自估的上下文量，比 API 上报的末次 prompt 多一个固定的系统开销（约 6.4K token）。
- **codex**：末次有效 `last_token_usage.input_tokens ÷ 窗口` → 整数 `postTokens` → 快照 `used_tokens / context_window_size` → `used_percentage` 兜底；窗口缺失时隐藏，不猜 200K，结果钳到 `[0, 100]`，两位小数半偶舍入。

### qc（Qoder CLI）侧数据源

`wren-qc.py` 与上两列同构，差异主要在数据源（结论来自 qodercli 1.1.57 二进制内嵌
payload 文档 + 构造器静态核对 + 真会话抓包，由 T48-T58 守门）：

| 位置 | 来源 |
|------|------|
| cwd | `workspace.current_dir` 优先，回退 `cwd` |
| ↑in/↓out | transcript 累计。原生 `context_window.total_input_tokens` 是「最近一次请求」的上下文占用（官方文档注明 NOT a session total），`total_output_tokens` 宿主从不发送（1.1.57：调用方不填该字段），都不能当累计 |
| ctx% | `total_input_tokens`（精确值）→ `postTokens`（压缩后）→ transcript 末次有效请求 → `used_percentage` 兜底（整数时不补零，如 `23%/1M`）。qoder 的 `used_percentage` 是取整后的整数，同一份 payload 里的 `total_input_tokens` 才是精确值 |
| CH | `cacheRead / input_tokens`（qoder 的 `input_tokens` 已含 cache，分母直接用它，**没有** `inp >= cr` 之类的回退分支）；`cache_creation` 可能是对象（`ephemeral_5m/1h` 求和），只用于「会话是否有缓存活动」的显示判定 |
| 时长 | transcript 推算的会话年龄（首条记录 ts → now；宿主不发 `total_duration_ms`，v6 起不读 cost） |
| TTFT（首片延迟） | transcript 配对（与 cc 同式）：真 user → 首条 assistant，排除 tool_result 回填；`ttft_ms` 存量制，轮中显示上一轮值不闪烁 |
| 思考等级 | `model.preferences[id].reasoning.effort` ＞ 顶层字段 ＞ transcript 的 `runtime-config` 记录（真实 payload 通常只命中第三级） |
| 宽度 | `COLUMNS` → 控制终端（`os.ctermid()`）→ 80；窄档默认关（qoder 不给宽度通道，探针实锤），`WREN_QC_NARROW=1` 显式开后启用 ≤65 窄档，预算按实绘宽收 5 格 |

渲染差异一则：qoder 对 statusline 输出按 span 逐段重断言 `\x1b[2m`（Ink dimColor），
同色板观感比 cc/pi 偏暗，属宿主样式。

另有三处降级/工具行为差异：`WREN_DEBUG_DUMP` 写 stdin 原始字节（cc 侧重排 JSON）；
非法 JSON 走空对象降级出两行（cc 侧只出裸 cwd）；模型名去 `" Model"` 后缀归一化。
调试钩子：`WREN_DEBUG_DUMP=<path>` 把 stdin 原始字节落盘（qc / agy 侧；cc 侧同名变量写重排后的 JSON），用于未来 schema 变化时对齐。

### agy（Antigravity CLI）侧数据源

`wren-agy.py` 以 qc 为基底（`workspace.current_dir` 优先、两行输出），数据源改为 agy 的 statusline
payload + Gemini 格式 transcript（结论来自 agy 1.5.13 官方文档 + 真实语料核对 + 真机探针，由 T145-T207 守门）：

| 位置 | 来源 |
|------|------|
| stdin | 带 1s 超时读取（上限 8 MiB）；空/超时回退 `{}`（idle），避免 runner 不关 stdin 时挂死 |
| cwd | `workspace.current_dir` 优先，回退 `cwd`，最后 `os.getcwd()`；经 `_clean_text()` 净化 |
| ↑in/↓out/R | transcript 累计（`PLANNER_RESPONSE` 的 `input_tokens` / `output_tokens` / `cache_read_tokens`）；无 transcript 时回退 payload `context_window.total_input_tokens` / `total_output_tokens`、`current_usage.cache_read_input_tokens` |
| ctx% | `current_usage` 三项之和 → transcript 末次有效请求 → `used_percentage` 兜底；窗口未知时只显示 `xx.xx%`，不猜 200K。agy 的 `total_input_tokens` 是宿主自估的上下文量，比 API 上报的末次 prompt 多一个固定的系统开销 |
| CH | 最近一次有效请求的 `cache_read / (input + cache_read + cache_creation)`；原生 `current_usage` 仅在 prompt>0 时覆盖 transcript；**`input_tokens` 不含 cache**（见下） |
| TTFT | 最近一次 `USER_INPUT` → 其后首条 `PLANNER_RESPONSE`（同轮多步不覆盖；`source` 非 `USER_EXPLICIT` 不开窗）。`created_at` 是**秒级精度** → TTFT 量化到 1s（格式沿用 `fmt_ttft`） |
| 时长 | transcript 首条 `created_at` → now；负值/异常不显示（payload 没有时长字段） |
| 压缩 | agy transcript **没有压缩标记** → `compactions` 恒 0，CPn 段不显示 |
| 思考等级 | `model.effort`（`low..max`，仅多档模型有）；缺失不显示 |
| cost | `cost.total_usd` → `total_cost_usd` 回退；中性色；`estimated` 加 `~` 前缀；`subagent_usd>0` 显示 `\| sub:$x`；`(0,0.005)` 显示 `<$0.01` |
| 宽度 | `COLUMNS` → 控制终端（`ctermid`）→ payload `terminal_width` → 80（见下方探针表） |
| transcript_path | 原路径存在且是普通文件 → 用它；存在但不是普通文件 → **不回退**（按空 transcript 处理）；原路径不存在 → 把 `/.gemini/antigravity/brain/` 之后的部分重映射到 `$AGY_CONFIG_DIR`、`~/.gemini/antigravity-cli`、脚本同级目录（相对段含 `..` 拒绝）；仍找不到时用 `session_id` / `conversation_id`（白名单 `^[A-Za-z0-9_-]{8,64}$`）兜底 |

transcript 是 JSONL，只有 5 种记录：`USER_INPUT`（source=`USER_EXPLICIT`）、
`PLANNER_RESPONSE`（source=`MODEL`，带 token 字段）、`GENERIC` / `SYSTEM_MESSAGE` /
`ERROR_MESSAGE`。

- **token 口径与 Claude 相同，`input_tokens` 不含 cache**。真实会话里
  `cache_read[2]=8256` ≈ `input[0]+cache_read[0]=8272`，后续每轮 `cache_read ≈ 上一轮 input+cache_read`，
  所以 CH 公式 `cache_read/(input+cache_read+cache_creation)` 成立（transcript 没有 cache_creation，等于 `cache_read/(input+cache_read)`）；
  `↑in`/`R` 按 transcript 累计（与 cc/qc 同口径），payload totals 只作回退。
- **文件形态**：`transcript.jsonl` 是裁剪版（长字段截断，token 字段完整）；
  `chunks/transcript/*.jsonl` 只是同内容副本，不会滚动截断。
- **读取纪律**：缓存键 `agy-<sha1(path)[:16]>.json`，按字节 offset 增量读，与 cc/qc 共用 `$WREN_CACHE_DIR` 也不串味。
  只接受普通文件，目录 / 设备 / FIFO / socket 按空 transcript 处理（`/dev/zero` 不会挂死、FIFO 不会阻塞）。
  单行超过 **8 MiB** 整行跳过、后续行照常聚合；单行跳过上限 64 MiB，超过则本次停止、offset 不前进。
  同一机制也适用于 `wren-cc.py` 与 `wren-qc.py`（D11 起三宿主一致）。

宽度链（真机三通道实测）：

| 场景 | COLUMNS | payload `terminal_width` | 控制终端列数 |
|------|---------|--------------------------|--------------|
| 全宽 tab（51 列） | 未设置 | 50 | 50 |
| 窄 pane（13 列）首次调用 | 未设置 | **80（陈旧）** | **10（正确）** |
| 同 pane 稳定后 | 未设置 | 10 | 10 |

agy 的 `sh -c` 不导出 `COLUMNS`；payload 的 `terminal_width` 在启动首帧可能是陈旧的 80；
`os.ctermid()` + `os.get_terminal_size` 从第一帧就准。所以探测链把控制终端放在
`terminal_width` **之前**，否则窄 pane 首帧会按 80 列排版、换行错位。

宿主约束（agy 1.5.13 真机探针）：statusline runner 在约 **5.0s** 后 SIGKILL 脚本并计一次失败
（`statusline: command failed: signal: killed (stderr: ) (failure 1/30)`），且超时**从进程创建起算**
（含 `sh` / pyenv shim / 解释器启动，不是从脚本的 `main()` 起算）；失败后立即重跑、无退避；
连续 **30 次**失败自动禁用自定义状态栏（`Statusline disabled after %d consecutive failures.`，
要 `/statusline enable` 才恢复）。**新的触发会静默 SIGKILL 上一条还在跑的命令**（不计失败）——
所以慢一帧不只是丢一帧，还会吃掉进行中的那一帧。

**容灾**：任何路径都必须 rc=0、stderr 为空、恰好两行。`BrokenPipeError` 静默退出；其余 `BaseException`
走 `emit_fallback()`（短 cwd + `agy`，两行、不查 git/网络）；stdout 启动时 best-effort
`reconfigure(encoding="utf-8", errors="replace")`；payload 各字段按类型净化；缓存目录只读/损坏不影响渲染。

**运行时预算（R9）**：硬墙钟 `HARD_LIMIT_S = 3.0`，自**进程创建**起算（不是 `main()` 第一行）——
pyenv shim 那 0.7–1.0s 也计入。进程创建时刻从内核读：

| 平台 | 取法 |
|------|------|
| macOS | `proc_pidinfo(PROC_PIDTBSDINFO)` 尾部的 `pbi_start_tvsec/tvusec`。结构体长度随 macOS 版本变过（SDK 头 128B / `tvsec@112`，Darwin 24 实测 136B / `tvsec@120`），所以**不写死偏移**：在尾部按「像 epoch 秒、后一个 u64 像微秒」的特征找 |
| Linux | `/proc/self/stat` 第 22 字段 `starttime`（comm 可能含空格/括号，取最后一个 `)` 之后切分）与 `/proc/uptime` 相减 |

量不到（时钟跳变/平台不支持）时退回模块 import 时刻，与旧行为等价。

| 常量 | 值 | 说明 |
|------|----|------|
| `HARD_LIMIT_S` | 3.0s | 自进程创建起算的硬墙钟；宿主约 5.0s SIGKILL，留 ~2s 余量 |
| `STDIN_TIMEOUT_S` | 1.0s | stdin 软上限（实际取 `min(1.0, 剩余)`；预算耗尽时不进 select） |
| `GIT_TIMEOUT_S` | 1.5s | 单次 `git status` 软上限（cc/qc 用 3s；agy 的硬杀不允许） |
| `SCAN_BUDGET_S` | agy 1.0s（cc/qc 0.3s） | transcript 增量扫描软上限；到点 break，offset 只记到完整行尾，下次续读收敛 |
| `REAP_TIMEOUT_S` | 1.0s | 杀 git 整棵树后的回收等待上限（取 `min(1.0, max(0.05, 剩余))`） |
| git 子进程 `alarm` | `int(软超时) + 1`，实际 ≤2s | `_git_child_setup()` 在 exec 前设；父进程被 SIGKILL 后 git 到点自灭（所有 POSIX；Linux 另有 `PR_SET_PDEATHSIG` 更快） |

**看门狗（最关键的一刀）**：`main()` 第一行装 `setitimer(ITIMER_REAL)` / SIGALRM（提前 20ms 到点，
保证比各阶段「取剩余预算当软上限」的 deadline 先到）。到点：屏蔽信号 → `killpg` 杀 git → 记慢日志 →
输出兜底两行 → `os._exit(0)`。SIGKILL 本身拦不住，所以看门狗必须永远抢在宿主 ≈5.0s 之前；
平台没有 `setitimer` / `pthread_sigmask` 时静默跳过，不会因此崩脚本。

**信号**：`SIGTERM`/`SIGHUP`/`SIGINT` 的处理函数第一句就 `pthread_sigmask` 屏蔽后续信号
（宿主关 pane 时连发多次 SIGHUP，重入会多输出两行），再杀 git、兜底两行、rc=0。正常收尾也先屏蔽
信号再输出，`os._exit(0)` 不走解释器收尾——避免 pend 的 SIGALRM 再触发一次兜底。

`WREN_AGY_HARD_LIMIT`（秒）可覆盖硬墙钟并钳在 `[0.2, 4.0]`，非法值回落 3.0；
`WREN_AGY_SCAN_BUDGET` / `WREN_CC_SCAN_BUDGET` / `WREN_QC_SCAN_BUDGET`（秒）分别覆盖 agy / cc / qc
的扫描预算并钳在 `[0.01, 5.0]`，非法值分别回落 1.0 / 0.3 / 0.3（都属测试专用）。
实测最坏路径（管道不关 + git 挂起）约 2.6s；慢启动（shim 2.6s + stdin 不关）在 ≈3.0s 由看门狗收口，
不会再被宿主 SIGKILL。

进程年龄合理性上界 `STARTUP_MAX_S = 60.0`：状态栏进程活不过宿主的约 5 秒，算出超过 60 秒的
年龄只可能是量错了。Linux 侧 `/proc/uptime` 与 `starttime` 的时钟域是否一致（休眠时间是否计入）
随内核版本而异，本项目没有在真实 Linux 上验证过。这道上界是防御性加固：超上界的年龄当作量不到，
预算退回模块 import 时刻（R8 行为），避免万一算错时每帧都判定预算耗尽、只出兜底两行。

git 以**独立会话**（`start_new_session`）启动：超时、进程被 `SIGTERM` / `SIGHUP` / `SIGINT`
打断，以及 git 提前退出时都按进程组 `killpg` **整棵杀**（对齐 2026-10-12 测试护栏事故的教训——只杀直接
子进程会漏孤儿；`communicate` 正常返回后也补一次组清扫，清掉父进程已退出但仍在组内的孙进程）。
信号重入时 `_kill_git` 在 `p.communicate()` 异常后补 `p.wait()` 兜底；被打断时先清 git 进程树，
再输出兜底两行并 `rc=0`，既不漏进程，也不以信号死亡（agy 不记一次失败）。Linux 侧另有 `PR_SET_PDEATHSIG`
（`preexec_fn` 里 `prctl(1, SIGKILL)`）：wren 被 SIGKILL 时内核直接带走 git 本体。

cc 与 qc 侧同样如此（OP-03 起）：`git status` 以独立会话启动，超时、`SIGTERM` / `SIGHUP` /
`SIGINT` 与 git 早退都先 `killpg` 清掉整棵进程树（早退路径在 `communicate` 返回后补组清扫，
信号重入的 `_kill_git` 补 `p.wait()` 兜底），再输出兜底两行，`rc=0`，不漏孤儿、不以信号死亡。

**git 自带到期时间（所有 POSIX）**：`preexec_fn` 里、`exec` git 之前
`alarm(int(软超时) + 1)`（1.5s 软超时 → 2s）。定时器跨 `exec` 保留，而被接管过的信号
处置在 `exec` 时恢复默认（终止），所以**宿主 SIGKILL 掉 wren 之后，正在跑的 git 最多再活
约 2 秒就自行终止**，不再成为孤儿。Linux 上 `PR_SET_PDEATHSIG` 会在父进程一死时立即带走
git（比 2 秒更快）。已知边界：`git status` 正常不派生子进程；git 自己 fork 的子孙不继承
这个定时器——父进程活着时由 `killpg` 整棵清掉，父进程死了它们会跑到自然结束。

**启动开销与 shim**：`statusLine.command` 曾是裸脚本路径，靠 `#!/usr/bin/env python3`
起解释器。pyenv 机器上 `python3` 是 `~/.pyenv/shims/python3`，每次刷新都要经
`sh → env → shim(bash) → pyenv-exec(bash) → … → 真解释器`，实测 0.7–1.0s；结合
「新触发杀在跑的命令」，活动期间状态栏根本跑不完。

`wren install cc` / `qc` / `agy` 都会为宿主选一个非 shim 的解释器，把 `command` 写成「优先用、坏了回落」的片段：

```
[ -x '<解释器>' ] && exec '<解释器>' '<脚本绝对路径>'; exec '<脚本绝对路径>'
```

`[ -x ]` 与 `exec` 都是 shell 内建，解释器存在时零额外开销；解释器日后被卸载则自动
回落到脚本 shebang（原行为）。cc、qc、agy 三宿主共用这套机制；Codex 的 MCP `command`/`args` 选择见下方 Codex 小节。`WREN_PYTHON` 控制选择，
agy 侧 `WREN_AGY_PYTHON` 非空时优先于 `WREN_PYTHON`（取值语义相同）：

| 值 | 行为 |
|----|------|
| `off` | 不绕，裸脚本路径（`WREN_PYTHON=off`；agy 可单独用 `WREN_AGY_PYTHON=off`） |
| 其它非空 | 当解释器绝对路径用；不存在/未通过健全性检查则告警并按 `auto` 继续（不让安装失败） |
| 未设 / `auto` | `command -v python3` 解析到真解释器（最终目标不是 `#!` 文本）→ 裸路径；解析到 shim/包装脚本 → 在 PATH 各目录（跳过 shim 自己所在目录）与 `/opt/homebrew/bin`、`/usr/local/bin`、`/usr/bin` 里找第一个「最终目标是二进制 + 健全性检查通过」的 `python3` |

健全性检查（5s 上限，后台跑 + 定时 `kill -9` 直接子进程，不在 `$(...)` 里再 fork 子 shell）：
cc 与 qc 只要求 Python ≥3.8 且标准库可用；agy 额外要求 `hasattr(signal, "setitimer")`。
候选写**目录里的入口路径**（如 `/opt/homebrew/bin/python3`），不解析到 Cellar 深处（brew 升级会换目录），
也不选 `~/.pyenv/versions/…`（会被卸载）。一个都没有时 `log_err` 提示
`可设 WREN_PYTHON=/path/to/python3 绕开`（agy 侧提示 `WREN_AGY_PYTHON`），继续用裸路径（安装仍 exit 0）。
卸载对 cc、qc、agy 都放宽匹配：`command` 等于裸路径，或裸路径以单引号完整路径串出现在片段里都认
（解释器选择会随环境变化，不能只认字符串全等）；`enabled: true` 的清理仍只在 agy 模式下做。

**慢运行日志**：`$WREN_CACHE_DIR/agy-slow.log`（默认 `~/.cache/wren/agy-slow.log`；目录不可写时
退到系统临时目录），一行 JSON，最多保留 40 行。字段（不含任何路径/邮箱）：`ts`、`reason`
（`slow` / `watchdog`）、`phase`（`startup`/`stdin`/`scan`/`git`/`render`/`output`）、`since_start`、
`startup`、`stdin`、`scan`、`git`、`py`、`transcript`（0 = payload 没有 `transcript_path`；
1 = 有但不是普通文件；2 = 普通文件）、`git_skipped`、`git_timeout`、`stdin_timeout`、`scan_budget_hit`。
触发条件（任一，正常运行不产生 I/O）：看门狗触发；退出时 `since_start >= 1.5`；`startup >= 1.0`；
任一阶段降级标志。日志失败绝不影响两行输出。

写入纪律（R10）：

- **不得拖住退出**：日志在 daemon 线程里写，主线程最多等 `SLOW_LOG_WAIT_S = 0.25s`。
  日志位置是 FIFO、或家目录落在卡死/极慢的文件系统（NFS、被挂起的云同步目录）时，照样先出两行并退出；
  卡住的线程随 `os._exit(0)` 一起消失。线程只在收尾阶段起（git 之前不能有线程——`preexec_fn` 在多线程下不安全）。
- **临时文件 + 原子替换**：写到 `agy-slow.log.<pid>.tmp` 再 `os.replace`，读者只会看到完整的旧文件或
  完整的新文件；进程在写的中途被宿主 SIGKILL 也不会留下半行。带 pid 的临时名避免并发帧互相截断。
- **看门狗路径先出帧后记日志**：`_expire()` 的顺序是屏蔽信号 → 杀 git → 兜底两行 → 记日志（≤0.25s）→
  `os._exit(0)`，日志再慢也不会吞掉输出。
- **阶段耗时照实结算**：看门狗在某个阶段中途触发时，`_close_phase()` 先结算被打断阶段
  （`stdin` / `scan` / `git`）的耗时再记日志——`phase` 说在 git，`git` 字段就不会是 0。

**文本净化**：`model.display_name` / `model.id` / `model.effort` / cwd /
herdr 环境变量 / **git 分支名**统一走 `_clean_text()`——剥除 CSI（`\x1b[…final`）、OSC（`\x1b]…BEL|ST`）
和其它两字符 ESC 序列，去掉 Unicode Cc、bidi 控制符（U+202A–202E / U+2066–2069）、
U+200B，压平 Unicode 行界后 `strip()`；**保留** ZWNJ/ZWJ（U+200C/200D，复杂文字
模型名与路径要用）。所有进入 stdout 的文本字段都先净化，不可信 ESC 不会流出到宿主；
注入的 ESC 也不会影响本进程的着色。正常文本（空格、括号、连字符、CJK）逐字不变。

**token 取整**：transcript 与 payload 回退的 token 计数统一 `int()` 截断
（`output_tokens: 2.0` → `↓2`，`1234.7` → 按 1234 计）；`used_percentage`、cost、
时长、`ttft_ms` 保持原数值/小数语义。

接入形态与 cc/qc 相同：`~/.gemini/antigravity-cli/settings.json` 的 `statusLine` 写
`{type:"command", command:"<绝对路径>/wren-agy.py", enabled:true}`（安装器可能写成上文
的「优先快解释器」片段，`WREN_AGY_PYTHON=off` 时是裸路径）；宿主 `sh -c` 执行，
stdin JSON → stdout 两行，支持多行 + ANSI。`wren install agy` 会把残留的 `enabled:false`
改回 `true`（否则安装形同没装）；`wren uninstall agy` 只摘 wren 写入的 `type`/`command`
和等价缺省的 `enabled:true`，用户的 `padding` / `stack_with_default` / `enabled:false` 保留。
`/statusline` 可切换/删除。

### oc（opencode）侧：进程内插件，不是 statusline 命令

opencode 没有 statusline 命令协议也没有 `statusLine` 配置键，接入形态是 **TUI 插件**：规则拆分不改（`wren-oc.ts` 是排版纯函数，`wren-oc.tsx` 只把它渲成 JSX），
数据全部来自宿主内存里的 `api.state`（Solid store，slot 渲染函数里读即为响应式）。真机结论来自 1.18.33（tmux 读屏）与真会话导出，由 T96-T101 守门。

| 位置 | 来源 |
|------|------|
| cwd | `api.state.path.directory`（家目录用 `os.homedir()` 折叠）；wren 行1 就渲染在宿主底行原本显示 cwd 的那一格（hint 顶掉它） |
| 分支 / ahead-behind / 增删改 | 自己跑 `git status --porcelain=v2 --branch`（15s 轮询 + Solid signal），解析与 cc/pi 同一套；`api.state.vcs.branch` 只能给分支名，没有 ab 与脏文件分类 |
| ↑in/↓out / R | `session.tokens`（宿主维护的会话累计；`input`/`output` 与 per-message 求和等价） |
| CH | 最近一次**有效** assistant 的 `cache.read / (input + cache.read + cache.write)`（`OcInput.lastInputTokens/lastCacheRead/lastCacheWrite`，适配层反向扫描 messages 取 `in+cr+cw>0` 的末条；**不再用会话累计**） |
| CP | 会话内 `part.type == "compaction"` 计数（宿主没有现成计数；15s 轮询） |
| ctx% / 窗口 | 末条 `output > 0` 的 assistant 的四项 token 之和（`input`+`output`+`reasoning`+`cache.read`+`cache.write`，与宿主 `usage()` 同口径）÷ `api.state.provider[].models[].limit.context`；窗口未知则整段不显示 |
| TTFT | `min(part.time.start) − assistant.time.created`；轮中未落片时保留上一轮值（与 qc 同步），换会话清空 |
| 时长 | `session.time.created` → now（home 路由无会话，整段不显示） |
| 模型 / 思考等级 | `provider.models[modelID].name`（回退 `modelID`）与末条 assistant 的 `variant`；**oc 侧默认传空串不渲染**：宿主同一行左组已显示 |
| herdr 位置 | `HERDR_WORKSPACE_ID` / `HERDR_TAB_ID` / `HERDR_PANE_ID`（与 pi 同） |

形态与降级的五点不同：

- **slot**：v1（1.18.x）没有 statusline 专用 slot，用 `session_prompt` / `home_prompt` 的 **replace 模式**：把宿主自带的 `<api.ui.Prompt>` 原样重渲染（透传 `session_id/visible/disabled/on_submit/ref`），只多传 `hint`——宿主源码里 prompt 框下方那一行的左半是 `props.hint ?? cwd`，给了 hint 就顶掉 cwd，wren 两行落进那一格（多行会把该行撑高一行，不占 transcript）。slot 回调的第一参数是 `{theme}`，契约 props 在**第二参数**。契约意外变化时退回裸 Prompt（不给 hint），输入框仍在。
oc 的 CH 只经代码与离线夹具验证：本机没有 opencode 真会话，`--live` 对 oc 打印 SKIP，端到端数值未复核。

- **宽度预算（双预算）**：行1 与宿主那一行的右半（usage `162.4K (16%)` + `ctrl+p commands`）共处一行，预算 = 容器宽 − 右半实宽（按宿主 usage 同口径动态算）；行2 独占整行，预算 = 容器宽。行1 放不下时级联丢段（git 计数 → ahead-behind → cwd，分支有 14 格紧凑折叠档）、行2 梯子丢段（TTFT → CH → CP → ctx%，ctx% 有 `16%` 短形兜底）。home 路由的容器宽是 `prompt.max_width`（默认 75），不是终端宽。
- **去重**：oc 侧不渲染模型 · 思考（宿主 prompt 框内左侧同一行已有 `agent · model · variant`）；cwd 恢复显示——wren 行1 正好占了宿主原来显示 cwd 的那一格。其余宿主无此依赖。
- **崩溃隔离**：slot 渲染里抛异常会直接把整个 TUI 打到崩溃页（1.18.33 实测），因此取数与排版全包在 try/catch 里，失败时降级成一行裸 cwd + 徽标。
- **色档**：不做 256 档转换，直接给 RGB 十六进制（`<text fg>`），由宿主/终端决定降档；`NO_COLOR` 非空时逐行单色输出（不靠宿主配合）。
- **相对路径 spec**：payload 拷到 `<tui.json 同目录>/plugins/`，配置里写 `./plugins/wren-oc.tsx`（宿主按声明它的配置文件解析相对路径）。核心与适配层是两个文件，卸载时一并处理。

### codex（Codex CLI）侧数据源

Codex 0.177.4 的接入是实验特性 `tui_extensions_statusline` 加 MCP statusline provider。`wren-codex.py` 是长驻 stdio MCP server，`tools/list` 宣布 `statusline`，`resources/read` 从 `_meta["com.openai/codex-statusline-state"]` 取当前快照。宿主本身不给终端宽度，provider 解析 socket：非空 `HERDR_SOCKET_PATH` 只认它（必须存在且非目录，否则失败不回退）；为空但 `HERDR_SESSION` 非空时不探测；两者都空时才用默认规则（绝对 `XDG_CONFIG_HOME` 只查 `$XDG_CONFIG_HOME/herdr/herdr.sock`，XDG 为空且 `HOME` 绝对只查 `$HOME/.config/herdr/herdr.sock`；base 空/相对不探测，XDG 缺 socket 不回落 HOME）；socket 可用且 `HERDR_BIN_PATH`（绝对、常规、可执行）或 PATH 上 `herdr`，否则依次只读回退 `/opt/homebrew/bin/herdr`、`/usr/local/bin/herdr` 时向 herdr 查询：`agent list` + `pane layout` 共享 0.25 秒预算（每步 ≤0.2 秒），只传 `HERDR_SOCKET_PATH`/`PATH`/`HOME` 三个环境变量，不经 shell；失败、超时、非零退出或非法 JSON 时不显示坐标并写 5 秒负缓存。推荐前置 `herdr integration install codex`（用 `herdr integration status` 诊断）：Herdr Codex integration 的 SessionStart hook 会上报 `agent_session.value = thread_id`，provider 先走 Tier 1 精确匹配——候选必须 `agent == "codex"`、`agent_session.value == thread_id`、全局唯一该 thread_id，且 `cwd`/`foreground_cwd` 的 realpath 同时匹配 wren cwd 与快照 `thread.workspace.cwd`；命中后直接取该候选的 workspace/tab/pane 并归一化。无精确匹配时走 Tier 2 原启发式：候选只取 `agent == "codex"` 且 cwd/foreground_cwd realpath 等于 wren cwd；唯一候选若已有非空 `agent_session.value` 且不等于当前 thread_id 必须拒绝（防共享 daemon 首客户端环境错绑）。当 socket 来自默认发现（非显式 `HERDR_SOCKET_PATH`）时，Tier 2 选中的候选必须通过标题确认——即使单候选也要求 `terminal_title_stripped` 为字符串且含 `" | "`，前缀整段等于 `thread_name.strip()` 且 thread name 长度 ≥3，否则在 `pane layout` 前直接失败（只调用一次 agent list）；空/短 thread name 直接无坐标。显式 socket 保持旧行为：单候选可直接接受，多候选要求每个候选标题含 `" | "` 且 thread name 长度 ≥3 并唯一整段命中。唯一候选显示归一化的 `workspace_id:tab_id:pane_id`（真实 herdr 的 `tab_id`/`pane_id` 已带 workspace 前缀时按末段归一化，例如 `wC:t1:p5`）。查到唯一候选后从 `pane layout` 的 `rect.width` 取窗格宽度；layout 失败或缺失宽度时按宽档处理。结果按 `(wren cwd, thread.id, thread.name)` 缓存 5 秒，空缓存立即查询，最多滞后 5 秒。启发式边界：默认发现且无 `agent_session` 时，若同 cwd 存在同名线程仍可能误认；宁缺勿错只覆盖标题缺失、冲突或歧义的场景。

| 位置 | 来源与口径 |
|------|------|
| cwd / git / herdr | cwd 优先快照 `thread.workspace.cwd`，回退 `$CODEX_HOME/state_*.sqlite`；git 在 cwd 执行 `git status --porcelain=v2 --branch`，按 cwd 缓存 7 秒（距最近活动超过 300 秒的空闲期改为 60 秒，任何活动立即恢复 7 秒），子进程超时 ≤0.8 秒且瞬时超时不写负缓存。herdr 坐标不读 `HERDR_*_ID` 环境变量（codex 从不读取它们），而是按上文规则经 `agent list` 解析：Tier 1 `agent_session.value == thread_id` 精确匹配优先于标题，Tier 2 cwd/标题启发式拒绝绑定其它 thread id 的候选；显示归一化的 `workspace_id:tab_id:pane_id`。 |
| 模型 / 思考等级 / 徽标 | 模型从快照 `thread.model.display_name/id/provider` 回退 SQLite，思考等级取 `thread.model.reasoning_level` 回退 SQLite，宿主徽标固定为 `codex`。 |
| 历史路径 | `CODEX_HOME = os.environ.get("CODEX_HOME") or ~/.codex` 是唯一根。`state_*.sqlite` 用 `mode=ro`，按文件名版本号整数倒序尝试（`state_10` 优先于 `state_9`，版本号解析不出来的排最后），全部库共享 0.25 秒查询预算（每连接 timeout 与 `busy_timeout` 取 `min(100ms, 剩余)`），先 `PRAGMA table_info(threads)` 探测字段（无 `threads` 或 `rollout_path` 跳过、缺列当 None，不按文件名版本白名单）；查询结果按 thread_id 缓存（命中 10 秒、未命中 2 秒；已命中的结果在 SQLite 文件变化时立即失效）。rollout 由 SQLite 的 `threads.rollout_path` 定位且必须 realpath 落在 `CODEX_HOME` 内；缺失或越界时只在 `$CODEX_HOME/sessions/` 有界扫描（受 read 截止时间约束、软链同样校验不越界），不使用没有 `rollout_path` 的 `session_index.jsonl`。rollout 文件被替换（dev/ino 变化或 mtime 回退）时重置解析状态。 |
| ↑in / ↓out / R | Codex 的 `input_tokens` 是 gross input，包含 cached 与 cache_write；`↑in` 取 `other_input_tokens`，缺失时为 gross 减 cached 与 write，`↓out` 取 output，`R` 取 cached。 |
| CH | 最近一次有效 `last_token_usage`：`cached_input_tokens / input_tokens`。有效记录要求数字非负、`input_tokens > 0` 且不小于 cached+write；按 D2，`session_cr + session_cw + last_cr + last_cw > 0` 才显示，门控通过且末次 cached 为 0 显示 `CH0.00%`，结果钳 `[0,100]`、两位小数半偶舍入。`token_count` 与 `token_usage_record` 并存时同语义取最新，不相加。 |
| ctx% / 窗口 | 顺序是末次有效 `last_token_usage.input_tokens ÷ 窗口` → `postTokens` → 快照 `used_tokens / context_window_size` → `used_percentage`。窗口缺失就隐藏，不猜 200K，结果钳 `[0,100]`、两位小数半偶舍入；窗口与 CH 同源。 |
| CPn / TTFT | CPn 计顶层 `compacted` 事件。TTFT 取最新完成 turn 的 `time_to_first_token_ms`，活动 turn 沿用上一完成 turn，切 thread 清空。 |
| 时长 / cost | 时长是会话年龄，用 `created_at_ms` 或首条 `session_meta` 时间戳到 now，`age >= 0` 才显示。cost 只取快照可选字段，缺失即隐藏，绝不造数。 |
| 宽度与 UI 上限 | 宽度取自 herdr `pane layout` 的 `rect.width`：≤65 窄档、≥66 宽档（与 cc/qc/agy 一致）；已知宽度时单行上限 `min(120, width - 2)` display cells（`CODEX_FOOTER_MARGIN_CELLS = 2`），未知宽度保持 120。窄档对齐 agy：行 2 用 `|` 无空格连接 `in/out`（无箭头，如 `12K/3K`）、`◈` 两位 CH、四分位图标 `▂▄▆█` + 整数 ctx%、`⏱` TTFT、去掉 `[1m]` 与 ` · ` 短思考等级（`_THINK_SHORT`）的模型、cost；丢弃 R、CP、时长与精确 ctx%；行 1 保留 cwd/git/herdr/codex 徽标（丢时长）。渲染树限制为 JSON ≤64 KiB、叶文本 ≤16 KiB、非空节点 ≤256、深度 ≤16；颜色只用 `statusline.d.ts` 允许的 token。 |
| 资源与降级 | 单次 `resources/read` 总预算 ≤1.5 秒，其中 herdr 查找 0.25 秒（agent list + pane layout 共享，负缓存 5 秒、正缓存 5 秒）、rollout 扫描 0.25 秒、SQLite 只读共享 0.25 秒、sessions 回退同样受 1.5 秒截止时间约束、git ≤0.8 秒；内存状态按 cwd/thread/rollout/herdr 分 LRU 64（无只写不读的整树缓存），单行 >8 MiB 跳过，单行跳过上限 64 MiB，目标 RSS ≤40 MiB。数据故障返回上次树或最小两行合法 UI tree，只有协议级非法才报 JSON-RPC error；stdin EOF、BrokenPipe、TERM/HUP/INT 先清 git 进程组再 rc=0 退出。 |
| 安装 / 卸载 | `wren install codex` 写 `[features] tui_extensions_statusline=true`、`[mcp_servers.wren-statusline]` 的 `command`/`args`、合并 `env_vars`（追加缺少的 `HERDR_SOCKET_PATH`、`HERDR_BIN_PATH`、`HERDR_SESSION`、`XDG_CONFIG_HOME`，保留已有元素/顺序；后两项转发避免命名会话或自定义 XDG 目录被误探测默认实例；按 TOML 字符串数组解析单双引号/尾逗号/多行，不用 JSON 解码，非法数组拒绝且不动配置）、`[tui] status_line_provider={server="wren-statusline",tool="statusline"}`；备份 `config.toml.wren-bak`（写在解引用后的真实路径一侧），写 sidecar `.wren-codex-state.json`（记录 `env_vars_original` 原文或 null；旧 schema-1 sidecar 缺该字段时重装从当前 config.toml 重新采样原文，不当作 null）；重装时 command/args/payload_sha256 与全部原始状态（含 `env_vars_original`、`env_vars_version` 的严格类型/值）均未变则保持 sidecar 字节不变，任一变化则重写（C7-2）；旧版 v1 sidecar 升级时若当前 `env_vars` 已偏离 v1 安装结果（用户手动编辑），以升级前 `env_vars` 原文为新恢复基线、不认领用户追加项，未编辑则保留旧原文还原。卸载只删自身键并在仍是安装值时还原 feature；当前 `command`/`args` 仍等于我们写的值时，用 `mcp_command_original`/`mcp_args_original` 原文逐键还原（原本没有 args 就删掉我们加的那条，语句保证以换行结尾），表内其它键与用户安装后新增的键一律不动，旧 sidecar 的 `mcp_block_original` 读取时忽略；sidecar 记录 `env_vars_version`（缺失且有 `env_vars_original` 视为旧版 1，只认前 2 项；值 2 只认 4 项；未知/非法版本保守不动 `env_vars`）；当前 `env_vars` 仍等于原始数组加当前版本对应名字时还原原始数组（原文逐字节，原始为 null 则删除键），只剩我们的键时删空表；缺失或损坏 sidecar 时保守不删。表身份用键元组（`["mcp_servers.wren-statusline"]` 不与 `[mcp_servers.wren-statusline]` 碰撞，`[mcp_servers."a.b"]` 与 `[mcp_servers.a.b]` 并存）；根级与 `[mcp_servers]`/`[tui]`/`[features]` 下以管理键为首段的点号键拒绝；`check` 同时探测 payload 目录可写；相对 `CODEX_HOME` 规范化为绝对路径；点号两侧空白合法，多行字符串按定界引号识别（`#` 不当尾注释复制）；丢失 sidecar 的旧安装只认 `command == payload` 且无 args，或 `args == ["-u", payload]` 两种形态。`WREN_PYTHON=auto` 复用 `pick_python`，无 shim 写 `command=payload` 并省略 args，有 shim 或显式路径写 `command+args`。安装后重启 TUI，在 `/experimental` 开启 Custom status line，再用 `/statusline` 选择 provider。 |

## 安装器行为

改配置之前会先校验。`settings.json` 解析失败、顶层不是对象、`statusLine` 不是对象且不等于要写的命令、
或它所在目录不可写，都在产生任何副作用之前 exit 1。
写入时只动 `statusLine` 一个键，其余键和它们的顺序原样保留，已有 `statusLine` 是对象时往里合并。
首次安装把原文件留底到 `<settings>.wren-bak`，重复安装不覆盖；卸载按解引用后的真实路径清理
`.wren-bak` / `.wren-tmp`（cc/qc/agy/oc/codex 一致）。落盘是写 `.wren-tmp` 再 `os.replace`。

卸载只删自己的东西。目标链接不是指向本工具 payload 的、`statusLine` 不指向 `wren-cc` 的，只提示
`left alone` 不动。`install` 和 `uninstall` 重复执行都退出 0。

`install cc`、`install pi`、`install qc`（别名 `qoder`）、`install agy`（别名 `antigravity`）、`install oc`（别名 `opencode`）各只动一侧，`install codex` 只动 Codex 侧；装 cc/qc/agy/oc/codex 时需要 python3，只装 pi 时不需要。qc 的 `statusLine.command` 写绝对路径（`$QODER_CONFIG_DIR/wren-qc.py`，与 qoder 官方引导一致）。装机前若目标位置已有内容不同的
同名文件（含软链，解引用后比较），先告警再覆盖。`$PI_EXT_DIR` 里若还留着旧的手工副本 `odo.ts`，
会提示 pi 会把两个 footer 都装上，不会替你删。

qc 侧：`install qc` 拷 payload 到 `$QODER_CONFIG_DIR/wren-qc.py` 并写 `$QODER_SETTINGS`；
卸载反向操作（同样只删自己的东西）。前置校验对所有要写配置的宿主先行：任一 settings
读不懂或写不进，连一个 payload 都不装（T67 守门）。

agy 侧：`install agy` 拷 payload 到 `$AGY_CONFIG_DIR/wren-agy.py`（默认 `~/.gemini/antigravity-cli/`，
settings 在该目录的 `settings.json`，**不是** `~/.gemini/settings.json`）并写 `$AGY_SETTINGS` 的
`statusLine`（默认绕开 python3 shim，command 是「优先快解释器」片段；`WREN_AGY_PYTHON=off`
回到裸绝对路径，详见上文「启动开销与 shim」），同时确保 `statusLine.enabled = true`
（残留 false 会让安装形同没装）。卸载只摘 `type`/`command` 与等价缺省的 `enabled:true`，
保留用户的 `enabled:false` / `padding` / `stack_with_default`；碎片化的 command 只要含
wren 的裸路径（单引号完整路径串）就认（T160-T163、T181/T182 守门）。

oc 侧：`install oc` 拷两个 payload（`wren-oc.tsx` + `wren-oc.ts`）到 `<tui 配置同目录>/plugins/`，
并在 `tui.json` / `tui.jsonc` 的 `plugin` 数组里加一条 `./plugins/wren-oc.tsx`。因为宿主只把 TUI 插件当 npm 包安装
（`opencode plugin <本地文件>` 会找 `package.json` 而失败），配置是 wren 自己做**文本级定向编辑**：
保留注释与排版，不重新序列化；用 JSONC 词法扫描（字符串转义、行/块注释、空白、逗号）定位 `plugin`
数组元素边界，插入/删除按词法单元区间操作：对象插入的逗号落在最后一个值词法单元之后、其后注释之前；
删除元素连同相邻逗号一起删（优先前面的），沿用原文件行尾（CRLF 全程 CRLF）、保留注释与尾逗号，空数组、多行、CRLF、尾随逗号都处理；无注释结果须为合法 JSON，
有注释时剥注释后须为合法 JSON。
未显式设 `OPENCODE_TUI_CONFIG` 时：已存在的 `tui.jsonc` 优先接管（用户手写的那个），两个都没有则新建 `tui.json`。
宿主两个文件都读并分层合并，所以只改其中一个不会跟另一个打架。卸载后可能留下空的 `"plugin": []`（宿主视为无插件）。

`wren` 自己经 `cli-zoo-install.sh` 软链到 `$PREFIX` 后，仍能定位同目录的 payload。行 1 尾部有一个
灰字宿主徽标 ` | cc`、` | pi`、` | qc`、` | agy`、` | oc` 或 ` | codex`，同屏开多个 agent 时一眼能区分。

## 环境变量与退出码

| 变量 | 默认 | 作用 |
|------|------|------|
| `PREFIX` | `/usr/local/bin` | **只用于 `wren` 本体**（`cli-zoo-install.sh` 的软链）；cc payload 落点跟随 settings.json 同目录 |
| `PI_EXT_DIR` | `$HOME/.pi/agent/extensions` | pi 扩展目录 |
| `CLAUDE_CONFIG_DIR` | `$HOME/.claude` | Claude Code 配置目录（CC 官方支持的重定向变量，wren 跟随它定位 settings） |
| `CLAUDE_SETTINGS` | `$CLAUDE_CONFIG_DIR/settings.json` | 要改的 settings 文件（显式设置时优先级最高） |
| `QODER_CONFIG_DIR` | `$HOME/.qoder` | Qoder CLI 配置目录（qoder 官方同名重定向变量，wren 跟随它定位 settings 与 payload 落点） |
| `QODER_SETTINGS` | `$QODER_CONFIG_DIR/settings.json` | qc 侧要改的 settings 文件（显式设置时优先级最高） |
| `AGY_CONFIG_DIR` | `$HOME/.gemini/antigravity-cli` | Antigravity CLI 配置目录（settings 在这里的 `settings.json`，**不是** `~/.gemini/settings.json`） |
| `AGY_SETTINGS` | `$AGY_CONFIG_DIR/settings.json` | agy 侧要改的 settings 文件（显式设置时优先级最高）；payload 落点 = 它同目录的 `wren-agy.py` |
| `CODEX_HOME` | `$HOME/.codex` | Codex 配置、rollout、SQLite 与 provider 状态的根目录；所有 Codex 路径都从此变量派生。 |
| `WREN_CODEX_GIT_IDLE_S` | （不设，300s） | 测试旋钮：空闲判定阈值（秒，钳在 `[0.01, 3600]`，非法回落 300） |
| `WREN_CODEX_GIT_IDLE_TTL_S` | （不设，60s） | 测试旋钮：空闲期 git 缓存 TTL（秒，钳在 `[0.01, 3600]`，非法回落 60） |
| `WREN_PYTHON` | `auto` | cc/qc/agy/codex 状态栏解释器：`off` = 裸脚本（走 shebang）；`auto` = 绕开 python3 shim 挑真解释器；其它非空值当作解释器绝对路径（不可用则告警并按 `auto` 继续） |
| `WREN_AGY_PYTHON` | （不设） | agy 专用覆盖：非空时优先于 `WREN_PYTHON`（取值语义同上）；设成 `off` 可让 agy 单独走裸路径 |
| `WREN_AGY_HARD_LIMIT` | （不设，3.0s） | agy 硬墙钟覆盖（秒，钳在 `[0.2, 4.0]`），测试专用 |
| `WREN_AGY_SCAN_BUDGET` | （不设，1.0s） | agy 单帧扫描预算覆盖（秒，钳在 `[0.01, 5.0]`，非法回落 1.0），测试专用 |
| `WREN_CC_SCAN_BUDGET` | （不设，0.3s） | cc 单帧扫描预算覆盖（秒，钳在 `[0.01, 5.0]`，非法回落 0.3），测试专用 |
| `WREN_QC_SCAN_BUDGET` | （不设，0.3s） | qc 单帧扫描预算覆盖（秒，钳在 `[0.01, 5.0]`，非法回落 0.3），测试专用 |
| `OPENCODE_CONFIG_DIR` | `${XDG_CONFIG_HOME:-$HOME/.config}/opencode` | opencode 配置目录（opencode 官方同名重定向变量） |
| `OPENCODE_TUI_CONFIG` | `$OPENCODE_CONFIG_DIR/tui.json`（存在 `tui.jsonc` 时优先接管） | oc 侧要改的 TUI 配置文件；payload 落点 = 它同目录的 `plugins/` |

退出码：`0` 成功 / `1` 写入失败 / `2` 参数错误 / `3` 依赖缺失（python3 或 payload）。
装 cc / qc / agy / oc / codex 都要 python3（cc/qc/agy 用它合并写 settings.json，oc 用它做 JSONC 定向编辑，codex 用它编辑 config.toml）；只装 pi 不需要。

## `wren-pi.ts` 相对 pi 上游的有意修改

（`wren-cc.py` 未改；括号里是对应的守门用例）

- **`fmt` 补 1000K 守卫**：`999_500~999_999` 显示 `1.0M`。pi 内置的 `formatTokens` 上游同样会渲染 `1000k`，
  `ccstatusline` 与 `wren-cc.py` 都守这条，这里有意不跟上游（T28）。
- **ctx% 改用 `ctx.getContextUsage()`**：不再手算。手算会漏 `cacheWrite`，且压缩后会把压缩前的旧值一直挂着
  改用权威 API 后，压缩后暂不可知时显示 `?`（T29）。
- **家目录折叠改用 `os.homedir()`**：原来的 `/Users/...` 硬编码在 Linux 与自定义 `HOME` 下不生效（T30）。
- **`CH` 改两位小数**：与 `wren-cc.py` 对齐（pi 内置 footer 是一位）（T31）。
- **git 段改为与 `wren-cc.py` 同一套解析**：一次 `git status --porcelain=v2 --branch` 全拿分支 / ahead-behind / 增删改，
  渲染 `↑a↓b +增 ~删 ✱改`。旧的 `⇡a⇣b` 与「porcelain 行数当脏文件数」都不分类、还混进重命名，
  且要跑三次 git 子进程（T32 做跨实现比对）。
- **detached HEAD 判定改由 porcelain 的 `# branch.head` 推导**（`(` 开头即无分支），
  不用 `getGitBranch()` 的返回值：pi 对真 detached 与名为 `detached` 的真分支返回同一字符串，无法区分（T38）。
- **CH 显示规则**：会话有缓存活动才显示，末次 `cache_read=0` 显示 `CH0.00%`，否则隐藏；压缩后显示上一条有效请求的旧值（与 cc 统一，T41/T194）。
- **行内布局**：删掉右对齐/pad，`·` 分隔，thinking 缺省不显示，与 `wren-cc.py` 逐字同构。
- **长目录/长分支折叠**：预算驱动，逐级降级（头2尾2 → 头1尾2 → 尾2 → 尾1 → 末级字符截断），
  按显示宽计算（全角算 2 格），折叠结果与色档无关；分支 >24 折叠为头 8 + `…` + 尾 15。
  宽度来源分宿主：pi 用 `render(width)`，
  CC 用 `COLUMNS` 有则用、无则 80 兜底（T42/T43/T45/T46）。整行出口再各做一次硬截断
  （pi 的 `truncateToWidth` / CC 侧等价实现），公式算偏也不会溢出。

## 测试

测试共 **214** 条：`bash .test_scripts/wren-test.sh`（结果写入 `.test_res/wren-test-res.md`）。
Codex provider 入口（C5 各模式）：`python3 .test_scripts/wren-codex-test.py --protocol --ui --render --metrics --install --signals --bench`；对拍器用 `python3 .test_scripts/wren-ch-verify.py --fixtures --host codex` 或 `--live --host codex`。测试护栏（`wren-codex-test.py` 的 `Guard` 与 `wren-ch-verify.py` 的 `CodexGuard`）记录每次 spawn 的进程组 id，`evidence()` 用 `ps -axo pgid=` 断言这些组内没有任何进程（含僵尸），并保留零残留子进程/零新增僵尸检查。
CH/ctx 的独立对拍器：`python3 .test_scripts/wren-ch-verify.py --fixtures`（离线夹具）与
`--live`（只读扫描本机真实会话）。用例清单见 `.test_task/wren-test.md`，入口汇总见
`docs/testing.md` 与仓库根的 `AGENTS.md`。

## Dracula 主题（v5 起，六侧同款色板）

| 元素 | 色 | 色值 |
|------|------|------|
| cwd / 分隔线 / herdr / CP / 宿主徽标 | 注释灰 | `#6272a4` |
| 分支名 | 紫 | `#bd93f9` |
| `+增` | 绿 | `#50fa7b` |
| `~删` | 红 | `#ff5555` |
| `✱改` | 黄 | `#f1fa8c` |
| token / 时长 | 前景白 | `#f8f8f2` |
| CH / 思考等级 | 青 | `#8be9fd` |
| `TTFT` | 绿 <5s、白 5-20s、黄 20-60s、红 >60s | 四档突变（同 ctx% 的哲学，不做渐变）；阈值取自实测分布（中位 13.2s / p90 92.6s）。**判据是屏幕显示值**（<10s 一位小数、≥10s 四舍五入整秒）：`TTFT 20s` 恒白、`TTFT 21s` 起恒黄，避免同值两色 |
| 模型名 | 粉 | `#ff79c6` |
| ctx% | 绿 ≤70、黄 70<p≤90、红 >90 | 三档突变，pi 内置语义；不做渐变 |

降级与开关：

- `NO_COLOR` 非空 → 全部裸文本（测试也用它跑明文断言）。
- CC 侧：`COLORTERM ∈ {truecolor, 24bit}` → truecolor 精确色值；否则 256 色近似。
  statusline 的 stdout 不是 tty，不能拿 `isatty()` 判，只有这两级。qc 与 CC 同判定（同为
  statusline stdout）；真会话实测 truecolor 码原样透传，仅叠加宿主 dim（见上文渲染差异）。
  agy 同判定，真机 truecolor 透传正常。
- pi 侧：色档取 `theme.getColorMode()`（宿主公开 API，主题热切换时随 footer 工厂重求值）；`NO_COLOR` 优先于宿主判定。
- oc 侧：不做 256 档转换，直接给 RGB 十六进制（`<text fg>`），由宿主/终端决定降档；
  因此只有 truecolor 一级（现代终端都能显示），旧终端由宿主自己近似。
- 两档色值都离线预计算硬编码（256 档按 pi 宿主的 `rgbTo256` 算法算好，cc / qc / agy 同一张表）。
- **假定深色终端底色**：Dracula 为暗底设计（白底下黄/前景/绿/青的 WCAG 对比度 <1.5:1 基本不可读），
  光背景需求请用官方 Alucard 色板，此处不支持。
- 已知降级：tmux 默认不透传 `COLORTERM`，tmux 内 CC 侧会落在 256 色档，属预期行为。
