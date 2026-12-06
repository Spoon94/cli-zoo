# wren 缓存命中率（CH）诊断

按宿主记录 CH 偏差来源的只读取证；结论先行，每项附命令与输出。本轮只覆盖 cc。

## cc

**结论先行**

1. **累计口径被重复行放大 2.0–2.5 倍，但 CH（末次请求）不受影响**：本会话 `2cb1a068…` 的 `↑in` 逐行累计是去重值的 **2.16 倍**（`↓out` 2.53×、`R` 1.87×），四个会话复核倍数 1.87–2.58；重复行是同一 `message.id` 的流式快照/重复落盘，**末条请求的 usage 不变**，所以按末次请求定义的 CH 不变。只有改成累计口径才会被放大（本会话累计 CH 97.12%，去重累计 97.49%，末次 99.92%）。
2. **空/零 usage 条目会覆盖 transcript 末次值**：60,954 条 assistant 里 211 条（0.35%）为空/全零。其中 142 条是非 synthetic 模型的**流式半条**（27 个会话，123 条在同 `message.id` 后续还有完整 usage）；69 条是 `<synthetic>`（54 条 API error，15 条其它）。**4 个会话的最后一条 assistant 就是 synthetic 零 usage**（3 条 api_error），wren 的 transcript 回退会把 CH 归零/隐藏，而 Claude Code 自己的 `NF` 过滤会跳过 synthetic——这是「原生值 vs transcript 回退值」的真实分歧点。正常有原生 `current_usage` 时被掩盖。
3. **CH 不会取自子代理请求**：46 个主会话 `.jsonl` 里 `isSidechain` assistant 条目为 **0**；8,752 条 sidechain assistant 全部在 98 个 `<session>/subagents/agent-*.jsonl` 独立子代理 transcript 里（另有 16,012 条任意类型 sidechain 条目）。主会话的 `transcript_path` 指向主文件，所以「CH 取自子代理」的频率是 **0/46**。若将来宿主把 sidechain 条目并进主 transcript，wren-cc 目前不过滤 `isSidechain`，届时会取到子代理请求。
4. **`context_window.current_usage` 的构造已静态定位**：它是**本会话 messages 数组里最后一条有效 assistant 的 usage 原对象**（`Y3e` 反向扫描 + `NF` 过滤）；字段为 `input_tokens` / `output_tokens` / `cache_creation_input_tokens` / `cache_read_input_tokens`（`input_tokens` 不含缓存）；`total_input_tokens` 与 `used_percentage` 都是 `input + cache_creation + cache_read`（含缓存）。wren-cc 原生路径 `in+cr+cw` 与 CH=`cr/(in+cr+cw)` 与宿主语义一致。

### ① 逐行累计 vs 按 message.id 去重，以及 CH

命令（脚本在 `/tmp/ch_cc_focus.py`；全量统计在 `/tmp/ch_cc_global.py`）：

```
python3 /tmp/ch_cc_focus.py
```

输出（4 个不同会话）：

| 会话 | assistant 行 / 唯一 id | 重复 id | `↑in` 倍数 | `↓out` 倍数 | `R` 倍数 | 末次 CH | 累计 CH（原始/去重） |
|---|---|---|---|---|---|---|---|
| `-Users-spoon-Code-cli-zoo/2cb1a068…`（本会话） | 6376 / 3657 | 2719（不同 usage 的 0） | **2.16×** | 2.53× | 1.87× | 99.92% | 97.12% / 97.49% |
| `-Users-spoon-Code-skill-vault/ab5ab4c5…` | 5920 / 2582 | 3338（41） | 2.18× | 2.49× | 2.35× | —（末条 synthetic 零 usage） | 96.66% / 96.41% |
| `-Users-spoon-Code-skill-vault/b689a251…` | 7108 / 3081 | 4027（0） | 2.57× | 2.58× | 2.30× | 99.89% | 98.06% / 98.26% |
| `-Users-spoon-Documents-obsidian-Orbit/f3f56801…` | 8970 / 3922 | 5048（3） | 2.25× | 2.48× | 2.29× | 99.82% | 97.40% / 97.35% |

全量 144 个文件、60,954 条 assistant：

```
in 773,096,691 → 345,182,977（2.24×）
out 54,973,813 → 22,263,170（2.47×）
R 24,262,330,087 → 12,142,464,102（2.00×）
message.id 出现次数分布：1×9680、2×12099、3×6670、4×930 … 最多 35 次；重复 id 20,225 个
```

- 重复行是**同一条 assistant 消息的多次落盘**（流式快照/重复写），本会话 2,719 个重复 id 的 usage **全部完全相同**，且 occurrence 全部连续（non-contig=0）；b689a251 同样 0 个不同。
- 只有流式半条会让同一 id 的 usage 不同（ab5ab4c5 有 41 个、f3f56801 有 3 个）；去重保留最后一条 = 末次请求，CH 取到的仍是最终值。
- 结论：**重复累计只污染 `↑in/↓out/R` 账本（2.0–2.5×），不改写末次请求的 CH**；若 CH 采用累计口径则会被同步放大，且原始/去重的累计 CH 还会因 `in` 与 `R` 放大倍数不同而差 0.06–0.41pp。

### ② usage 为空/为 0 的条目

命令（`/tmp/ch_cc_scan.py`、`/tmp/ch_cc_last.py`）：

```
python3 /tmp/ch_cc_scan.py    # 零/空 usage 分类
python3 /tmp/ch_cc_last.py    # 流式半条与末条覆盖
```

输出要点：

```
assistant=60940  usage 非零=60729  usage 空/零=211（0.35%）
分类：all_zero+no_stop_reason 124；all_zero 18；all_zero+synthetic 15；all_zero+api_error+synthetic 54
非 synthetic 的流式半条：142 条 / 27 个会话（glm-5.3 97、mimo 12、grok-4.5 9、deepseek 5…）
  其中 123 条在同 message.id 后续还有完整 usage（同一条消息的流式快照）
最后一条 assistant 为空/零的会话：4 个（全部 model=<synthetic>，3 个 isApiErrorMessage=true）
```

- **场景**：① 流式进行中——半条 thinking/工具块先以 `{input_tokens:0, output_tokens:0}` 落盘，完整 usage 随后到达（142 条，123 条有后续）；② abort/API error——`isApiErrorMessage=true` 的 `<synthetic>` 条目，usage 全零（54 条）；③ 其它 synthetic 占位（15 条，含 "No response requested."）。
- **覆盖末次值**：wren-cc 的 transcript `accumulate()` 对每条 `type=assistant` 条目都写 `last_prompt_tokens/last_cache_r`（空 usage → 0），不区分 synthetic。**有 4 个会话最后一条就是这种条目**（3 个 api_error、1 个其它 synthetic），若走 transcript 回退，CH 会被隐藏；Claude Code 自己的 `NF` 会跳过 `<synthetic>`/synthetic 文本，`current_usage` 仍是上一条真实请求。流式半条的覆盖是瞬时的，同 id 完整条目到达后自我修正；但轮询恰好落在半条之后时会短暂隐藏 CH。
- 本机 `usage.iterations` 非空条目为 **0**（60,946 条 assistant usage），Claude Code `ble()` 的 iteration 分支在本机不生效。

### ③ isSidechain 与「CH 取自子代理」的频率

命令：

```
python3 /tmp/ch_cc_follow.py
find ~/.claude/projects -path '*/subagents/*' -name '*.jsonl' | wc -l
```

输出要点：

```
文件桶：main 46 / subagents 98（另有 0 个根部 agent-*）
sidechain assistant 条目：agent_files=8752  main_files=0
isSidechain（任意类型）：16012 条，全部在 subagents 文件
主会话最后一条有效 usage 是 sidechain：0 / 46
```

- 子代理会话有独立 transcript（98 个 `agent-*.jsonl`，8,752 条 assistant），主会话 `messages` 数组里没有 `isSidechain` 条目，CC 的 `Y3e` 也只在主 messages 里取末条。
- 所以实际状态栏的 CH **从不来自子代理**（0/46）；「取自子代理」只会在把 `transcript_path` 指向子代理文件时发生（当前宿主不这样做）。wren-cc 不过滤 `isSidechain`，这是潜在风险而非当前偏差。

### ④ Claude Code 程序包里的 `context_window.current_usage` 构造

程序包：`/usr/local/Caskroom/claude-code@latest/2.1.318/claude`（Mach-O x86_64，`claude --version` = 2.1.318；JS 以字符串形式内嵌在二进制里）。

命令与定位：

```
grep -abo "current_usage" <binary>   # 143722240 / 282563967 / 283948920
grep -abo "function Vst" <binary>    # 283948700
grep -abo "function Y3e" <binary>    # 281709446
grep -abo "function NF"  <binary>    # 281708519
grep -abo "function ble" <binary>    # 281706094
grep -abo "function ATr" <binary>    # 274017958
dd if=<binary> bs=1 skip=283948700 count=2200 | strings -n 4
```

构造代码（offset 283948700，原样摘录）：

```js
function Vst(e,n){let r=ATr(e,n);return{
  total_input_tokens:e?e.input_tokens+e.cache_creation_input_tokens+e.cache_read_input_tokens:0,
  total_output_tokens:e?.output_tokens??0,
  context_window_size:n,
  current_usage:e,                       // ← 原对象，即最后一条有效 assistant 的 usage
  used_percentage:r.used,
  remaining_percentage:r.remaining}}
```

调用点（offset 283951032）：`context_window:Vst(rt,Qe)`，其中 `rt=Y3e(y)`、`y=messages`（会话消息数组）。

取值链：

- `Y3e`（offset 281709446）：从 `messages` **倒序**找第一条 `NF()` 为真的条目，交给 `ble()`。
- `NF`（offset 281708519）：要求 `type==="assistant"`、`message` 里有 `usage`、`message.content[0].text` 不在 synthetic 集合 `h9e=new Set([oA,du,gR,dh,P2])`（`P2="No response requested."`，offset 270347333）、`message.model !== "<synthetic>"`、`isUnmetered !== true`；否则跳过。
- `ble`（offset 281706094）：把四个字段 `??0` 归一化；若 `usage.iterations` 是数组且非空，取最后一条非 advisor/compaction 的 iteration 覆盖四字段（本机 transcript 中 iterations 全为空/缺失，此分支未触发）。
- `ATr`（offset 274017958）：`used% = round((input_tokens + cache_creation_input_tokens + cache_read_input_tokens) / context_window_size * 100)`，钳 0–100。

字段与口径结论：

| 字段 | 取值 | 含缓存？ |
|---|---|---|
| `current_usage.input_tokens` | 最后一条有效 assistant 的 API usage 原值 | **不含**（缓存单列） |
| `current_usage.cache_creation_input_tokens` / `cache_read_input_tokens` | 同上 | 缓存字段本身 |
| `current_usage.output_tokens` | 同上 | — |
| `total_input_tokens` | `input + cache_creation + cache_read` | **含** |
| `used_percentage` / `remaining_percentage` | 用上面三者之和 ÷ `context_window_size` | **含** |
| synthetic 过滤 | `<synthetic>`、`No response requested.` 等 5 种文本、`isUnmetered` | 跳过，不参与末次值 |

因此 wren-cc 的原生路径（`native_prompt = input + cache_read + cache_creation`，CH = `cache_read / native_prompt`）与宿主语义一致；本次核查中 cc 侧唯一可复现的偏差面是 **transcript 回退不跳过 synthetic 末条**（4/144 会话）与**逐行累计未按 message.id 去重**（2.0–2.5×，只影响 `↑in/↓out/R`，不影响末次 CH）。

## agy 原生

**结论先行**

1. **静态可证实**：statusline payload 由 Go 函数 `store.BuildStatusLineData`（源路径 `third_party/jetski/cli/store/statusline_data_builder.go`）构造，类型在 `third_party/jetski/cli/types/statusline_external.go`；`context_window` 对象含 `total_input_tokens`、`total_output_tokens`、`context_window_size`、`current_usage`、`used_percentage`、`remaining_percentage`；`current_usage` 的类型是 `types.StatusLineCurrentUsage`，二进制里能查到 4 个 JSON tag：`input_tokens`、`output_tokens`、`cache_read_input_tokens`、`cache_creation_input_tokens`。
2. **静态不能证实**：`current_usage.input_tokens` 是否含缓存。Go 二进制被 strip（无 symtab/DWARF），`go tool objdump -s BuildStatusLineData` 无输出，无法从元数据读出赋值算式；只能看到字段名是 Anthropic 风格（`input_tokens` 与 `cache_read_input_tokens` 分开，像 Claude Code 的 `current_usage`，通常表示 input 不含缓存），但这是命名证据，不是语义证明。要定论需一次登录态真实抓取（见 ③）。
3. **两条路径的 CH 差异取决于上述语义**：若 `input_tokens` 不含缓存，原生 `cr/(in+cr+cw)` 与 transcript `cr/(in+cr)` 在 `cw=0` 时一致；若含缓存，原生分母会把缓存算两次，CH 从 ~99% 掉到 ~50%——与「数值明显不对」的体感一致，但本机现有证据（README 的真机 payload 字段表）没有记录该字段的口径，无法二选一。其它差异点：原生优先于 transcript；transcript 没有 `cache_creation` 字段；原生是 payload 生成时的最后一次 API 调用，transcript 末条是已落盘的 `PLANNER_RESPONSE`，流式中/失败轮两者会短暂不同。

### ① 静态构造：文件、定位方法、原样摘录

程序：`/usr/local/Caskroom/antigravity-cli/1.5.13,5999302598852608/antigravity`（Mach-O x86_64，225 MB；`/usr/local/bin/agy` 是 90B 的 bash wrapper，`AGY_CLI_DISABLE_AUTO_UPDATE=true exec …/antigravity "$@"`）。Go 1.2x 构建，符号表被 strip，但 pclntab 保留了函数名与源文件路径。

命令与命中：

```
$ grep -abo 'BuildStatusLineData' <binary>          # 112830952（pclntab 符号表）
$ grep -abo 'statusline_data_builder.go' <binary>   # 114594596
$ grep -abo 'statusline_external.go' <binary>       # 114282151
$ grep -abo 'current_usage' <binary>                # 175728419（唯一）
$ grep -abo 'json:"context_window"' <binary>        # 175824429
$ grep -abo 'json:"cache_creation_input_tokens"' <binary>  # 176966548
```

原样摘录（`dd … | strings -n 4`，字段名与 tag 成对出现）：

```
InputTokens
json:"input_tokens"
...
OutputTokens
json:"output_tokens"
CurrentUsage
json:"current_usage"
...
CacheReadInputTokens
json:"cache_read_input_tokens"
...
CacheCreationInputTokens"json:"cache_creation_input_tokens"
...
TotalInputTokens
json:"total_input_tokens"
...
TotalOutputTokens
json:"total_output_tokens"
ContextWindowSize
json:"context_window_size"
...
UsedPercentage
json:"used_percentage"
...
RemainingPercentage
json:"remaining_percentage"
```

类型与符号（同一二进制）：

```
types.StatusLineCurrentUsage            @175540691
types.statusLineDataInternal            @175540784
store.BuildStatusLineData               (gin/go function name)
third_party/jetski/cli/store/statusline_data_builder.go
third_party/jetski/cli/store/statusline_runner.go
third_party/jetski/cli/types/statusline_external.go
```

字段清单（与仓库 `zoo-scripts/wren/README.md` 的 agy 表一致）：

| 对象 | 字段 |
|---|---|
| `context_window` | `total_input_tokens`、`total_output_tokens`、`context_window_size`、`current_usage`、`used_percentage`、`remaining_percentage` |
| `current_usage`（`types.StatusLineCurrentUsage`） | `input_tokens`、`output_tokens`、`cache_read_input_tokens`、`cache_creation_input_tokens` |

**没能静态证实的一点**：这些字段的赋值来自哪条 usage、`input_tokens` 是否已含缓存。`go tool nm` 只列动态符号，`go tool objdump -s 'BuildStatusLineData'` 输出为空（Bazel 构建、符号被 strip）；二进制里也没有 payload JSON 示例/文档字符串（`current_usage` 全二进制只有 1 处，就是 struct tag）。所以此项只能靠真机抓取定论。

### ② 原生字段 vs transcript 字段，CH 会不会不同

| 维度 | transcript（`PLANNER_RESPONSE`） | 原生 `current_usage` |
|---|---|---|
| 输入字段 | `input_tokens`（实测**不含**缓存；`cr[n+1] ≈ in[n]+cr[n]`） | `input_tokens` + `cache_read_input_tokens` + `cache_creation_input_tokens`；input 是否含缓存**待证** |
| 缓存读 | `cache_read_tokens` | `cache_read_input_tokens` |
| 缓存写 | 无该字段 | `cache_creation_input_tokens` |
| 取值时点 | 最后一条已落盘 PLANNER_RESPONSE | payload 生成时的最后一次 API 调用（优先于 transcript） |

判断：

- **若原生 `input_tokens` 不含缓存**（Anthropic 语义，字段命名支持这一可能）：原生 CH=`cr/(in+cr+cw)`，transcript CH=`cr/(in+cr)`；`cw` 通常为 0 → 两条路径**结果相同**。差异只出现在 `cw>0`（原生分母更大、CH 略低）以及流式中/失败轮（原生可能已更新而 transcript 未落盘，或反之）。
- **若原生 `input_tokens` 含缓存**（Gemini `promptTokenCount` 语义）：原生分母 = `(in+cr)+cr+cw`，缓存被算两次；在 99% 命中率下会显示 ~50%，与 transcript 的 ~99% 相差极大。这正是「数值明显不对」的一个候选根因，但当前静态证据不能确认，需真机 payload 对账（同一轮同时取 payload 与 transcript，比较 `current_usage.input_tokens` 与 `transcript.input_tokens + cache_read_tokens`）。
- 另有一个确定的结构性差异：wren-agy.py 在 `native_prompt > 0` 时**无条件优先**原生值；即使两者语义一致，流式进行中/刚 abort 的帧也可能显示上一轮或半轮的原生值，而 transcript 回退值是最后一条完整落盘记录。

### ③ 真实抓取方案（若要做，需人批准；本轮未执行）

最小代价做法（不启动 agy 是本轮约束，故仅列方案）：

1. 备份 `~/.gemini/antigravity-cli/settings.json`，把 `statusLine.command` 换成一个 dump 脚本：`cat > /tmp/agy-sl-$(date +%s).json; printf '%s\n%s\n' '~' 'agy'`；保证两行输出契约。
2. 在一个 pane 里启动已登录的 agy，发一条足以触发 prompt cache 的消息（例如复用同一段长前缀两次），每次状态栏刷新都会落一份 payload。
3. 取同一会话的 `brain/<id>/.system_generated/logs/transcript.jsonl`，对最后一轮比较：payload `current_usage.input_tokens` vs transcript `input_tokens + cache_read_tokens`（相等 → 原生 input 含缓存；等于 `input_tokens` → 不含）。
4. 成本：一次登录态会话 + 两轮请求（可只用两条短消息，token 成本可忽略）；风险是必须临时改真实 settings 再还原；若命令写错会把状态栏搞坏（dump 脚本需保证 rc=0 两行）。

替代方案（不动真实配置）：`agy --help` 或官方文档若给出 statusline payload 字段说明即可直接引用；本机二进制内没有该文档字符串。

## agy 真机抓取（协调者 flint，2026-12-06 12:26）

**做法**：在独立 pane 里带着 `WREN_DEBUG_DUMP` 启动一个探针 agy（不改任何配置），发两轮「Reply with exactly the word hi」，部署中的 `wren-agy.py` 把每份 stdin 落盘，共 23 份。代价是两次模型请求。探针在信任提示上加过一条 `trustedWorkspaces`，已还原。

**结论先行**

1. **原生 `current_usage.input_tokens` 不含缓存**：第 2 轮是 `input_tokens=2173`、`cache_read_input_tokens=12630`、`cache_creation_input_tokens=0`，与真实 transcript 的最后一条 `PLANNER_RESPONSE` 逐字段相同。wren-agy 的原生公式 `cr/(in+cr+cw)` 正确，本例 85.32%。CH-02 留下的「含缓存会把 99% 算成 50%」这个候选根因被排除。
2. **payload 的 `transcript_path` 指向不存在的文件**：路径是 `~/.gemini/antigravity/brain/<id>/.system_generated/logs/transcript.jsonl`，真实文件在 `~/.gemini/antigravity-cli/brain/<id>/…`。本机 `~/.gemini/antigravity/` 是另一个目录，它的 `brain` 是空的。因此 wren-agy 在真机上**从未扫到 transcript**，一直走「无 transcript」的回退路径。
3. **回退路径上的账本与同行的 CH 对不上**：`↑in` 取 `total_input_tokens`，这是最近一次请求的上下文占用，含缓存。本例是 21165，不等于 `in + cr = 14803`。`R` 取最近一次请求的 `cache_read_input_tokens`。同一行里 `R ÷ ↑in = 59.7%`，CH 却是 85.32%。这很可能是人在 agy 上看到「数值明显不对」的出处。回退路径上也没有 TTFT 和时长。
4. **缓存未命中时 CH 被隐藏**：第 1 轮结束后的 5 份 payload 是 `input=14687`、`cache_read=0`，wren 按 `ch_cache > 0` 不显示 CH，只显示 `R0`。

**payload 序列（节选）**

| 序号 | agent_state | current_usage.input | current_usage.cache_read | total_input_tokens | total_output_tokens |
|---|---|---|---|---|---|
| 000–010 | 启动与第 1 轮进行中 | 无 | 无 | 0 | 0 |
| 011–015 | 第 1 轮结束 | 14687 | 0 | 21064 | 29 |
| 016–022 | 第 2 轮结束 | 2173 | 12630 | 21165 | 41 |

**与真实 transcript 的交叉核对**

```
transcript: ~/.gemini/antigravity-cli/brain/b4dd8baa-7f8e-4052-b2c7-75de4dc1ac35/.system_generated/logs/transcript.jsonl
  04:26:37 PLANNER_RESPONSE input=14687 cache_read=0     output=29
  04:27:23 PLANNER_RESPONSE input=2173   cache_read=12630 output=12
payload #022 current_usage: input=2173 cache_read=12630 output=12      （与 transcript 最后一条相同）
payload #022 total_output_tokens=41 = 29 + 12（会话累计输出）
payload #022 total_input_tokens=21165 ≠ 2173 + 12630 = 14803（是上下文占用，不是请求的 prompt 量）
若能读到 transcript，累计应为 ↑16860 ↓41 R12630；现在回退显示的是 ↑21165 ↓41 R12630。
```

**对 wren-agy 现状的影响**：真机上 `↑in ↓out R` 不是 README 承诺的「transcript 累计」，而是最近一次请求的数值；`↑in` 的含义（含缓存的上下文占用）也与其他宿主（不含缓存的输入）不同。

## pi

**结论先行**

1. **端到端 CH 正确，但会被「最后一条 aborted/error 的零 usage assistant」遮住**：最近 3 个真实会话喂给 wren-pi.ts 渲染，能显示 CH 的那条与独立算值一致（s1：显示 99.70% vs 独立 99.6990%）；s2 的最后一条 assistant 是 `stopReason=aborted / errorMessage="Request was aborted" / usage 全零`，wren-pi.ts 的 `last` 被它覆盖 → CH 整段消失，而上一条有效 assistant 的 CH 是 **99.99%**。s3 是只有一条 assistant 的新会话，`cacheRead=0`，按 `ch_cache>0` 规则本就不显示。
2. **无效条目全是 abort/error，不是流式半条**：全量 312 会话 6,101 条 assistant 中 239 条（3.92%）usage 全零，全部带 `errorMessage`；131 个会话的最后一条 assistant 就是这种条目。其中 54 个会话在它之前还有有效 assistant（42 个若跳过零条目本可显示 CH），77 个是只有 abort 的新会话。
3. **provider 分层结论：pi 的 `input` 不含缓存**：12 个 provider/model 组合（magpie / 9router / anthropic；openai-completions 为主，1 条 anthropic-messages）共 6,101 条 usage，`totalTokens == input + output + cacheRead + cacheWrite` **100% 成立**（例如 s1: 1532+475+507520=509527）。因此 wren-pi.ts 的 `cacheRead/(input+cacheRead+cacheWrite)` 公式与该字段语义一致，CH 数值本身没有偏差；偏差只来自「最后一条无效条目覆盖 last」与「cacheRead=0 隐藏 CH」两条显示策略。

### ① 端到端：真实会话 → getBranch() → wren-pi.ts 渲染

方法：取 `~/.pi/agent/sessions/*/*.jsonl` 中 mtime 最新的 3 个，复制到 `/tmp/pi_ch/sessions/`；按 `parentId` 从最后一条回溯出 branch 链；用 `.test_scripts/wren-test.sh` 同款 `tui-stub.mjs` + loader/harness（只把 BRANCH 从 env 改为 `BRANCH_FILE`，避开 8/14 MB 的 argv 上限），`WIDTH=120 NO_COLOR=1` 渲染。命令：

```
ls -t ~/.pi/agent/sessions/*/*.jsonl | head -3        # s1 8.1M, s2 14.2M, s3 51K
cp <3 files> /tmp/pi_ch/sessions/s{1,2,3}.jsonl
python3 /tmp/pi_ch/analyze.py                          # 构造 branch + 跑 harness + 独立算 CH
```

| 会话 | branch 条目 / assistant | 最后一条 usage（in/out/cr/cw） | 显示 CH | 独立算值 | 结论 |
|---|---|---|---|---|---|
| s1 `pi-kit 2026-11-21T12-34-23` | 3092 / 1353 | 1532 / 475 / 507520 / 0 | **99.70%** | **99.6990%** | 一致（差 <0.005） |
| s2 `pi-kit 2026-11-21T11-47-00` | 5022 / 1853 | 0 / 0 / 0 / 0（aborted） | 无 | 无（末条零） | wren 的 last 被 abort 覆盖；上一条有效 CH=99.99% 被隐藏 |
| s3 `ai_code-pi-kit 2026-12-05T08-37` | 6 / 1 | 13007 / 3 / 0 / 0 | 无 | 无（cr=0） | 无缓存新会话，按规则不显示（正确） |

s1 的渲染行（摘录）：

```
↑24.3M ↓890K | R658.3M CH99.70% CP2 | 0.50%/200K | deepseek-v4.1-flash · high
```

这与证据文件里 `wG:p3` 的累计值（↑24.3M / ↓890K / R658.3M）对得上；真机 pane 60 列时 CH 被折叠，属于布局而非口径问题。

### ② 无效条目与 last 覆盖

命令：

```
python3 /tmp/pi_ch/follow.py    # 全量 312 会话：最后一条 assistant 的 usage 分类
```

输出要点：

```
assistant 条目 6101，usage 全零 239（3.92%）；场景全部是 all_zero + errorMessage（aborted / Operation aborted）
312 会话：最后一条 assistant 有效 163、零/error 131、无 assistant 18
131 个末条零的会话：54 个之前还有有效 assistant（其中 42 个若跳过零条目本可显示 CH），77 个没有更早的有效 usage
示例：s2 的末条 stop=aborted err="Request was aborted" usage 全零；上一条有效 usage in=88 out=497 cr=664128 → CH=99.99%
```

wren-pi.ts 的实现：`for (const e of getBranch()) { … last = m; }`，对 assistant 不检查 `usage` 是否有效、也不看 `stopReason/errorMessage`；所以末条 abort/error 的全零 usage 会把 `last` 覆盖成零 → `promptTokens=0` → CH 不显示。它不会显示错误值，但会把最后一条真实请求的 CH 藏掉。

### ③ provider / model 分层与 input 口径

命令：

```
python3 /tmp/pi_ch/analyze.py    # 按 provider/model/api 聚合 usage 形态与 totalTokens 关系
```

输出要点（全量 6,101 条 assistant）：

| provider | model | api | n | totalTokens 关系 |
|---|---|---|---|---|
| magpie | group/deepseek-v4.1-flash | openai-completions | 2642 | tot=in+out+cr+cw 100% |
| magpie | bailian/qwen4-max | openai-completions | 627 | 同上 |
| 9router | zap | openai-completions | 618 | 同上 |
| 9router | forge | openai-completions | 559 | 同上 |
| magpie | glm/glm-5.4 | openai-completions | 543 | 同上 |
| magpie | kimi/k3.1-pro | openai-completions | 540 | 同上 |
| magpie | glm/glm-5.3-flash | openai-completions | 332 | 同上 |
| 9router | compose | openai-completions | 116 | 同上 |
| magpie | bailian/qwen3.8-max | openai-completions | 84 | 同上 |
| magpie | glm/glm-5.3 | openai-completions | 37 | 同上 |
| magpie | bailian/qwen3.8-flash | openai-completions | 2 | 同上 |
| anthropic | claude-haiku-4-5 | anthropic-messages | 1 | 同上（该条 usage 全零） |

- 全部 12 组的 `totalTokens` 都等于 `input + output + cacheRead + cacheWrite`，没有例外；`reasoning` 是独立字段但不额外加到 total（它包含在 output 口径里）。这证明 `input` **不含** `cacheRead/cacheWrite`，与 wren-pi.ts 的公式一致。
- 含 `reasoning` 字段的条目 5,269 条，不含的 832 条（多数是零 usage 的 abort 条目）；两种形态不影响 total 关系。
- 因此 pi 侧不存在 cc/agy 那种「input 是否含缓存」的口径风险；需要修的只是 ② 的 last 覆盖（过滤零 usage / `stopReason=aborted` / `errorMessage`）与 `cacheRead=0` 的显示策略（后者是产品决策，不是数值错误）。

## qc

**结论先行**

1. **本机全量 665 条 qoder usage 全部走「含缓存」分支，回退分支一次都没触发**：`inp >= cr` 665/665，`inp < cr` 0 条；用 `context_usage_ratio` 逐条验证的 658 条全部证明 `input_tokens` **包含缓存**（ratio × 1,000,000 == input_tokens，而不是 input+cr），其余 7 条没有 ratio 字段但也满足 `inp >= cr`。
2. **误判数为 0**：任务定义的「口径不含缓存且命中率低于 50%」请求需要 `inp >= cr` 且真实语义为不含缓存；本机语料没有任何一条属于这种情况（ratio 全部指向含缓存）。启发式的风险仍在——若未来某个 provider/版本输出「不含缓存」的 usage 且 `inp >= cr`，会被当成含缓存，CH 从真值 `cr/(in+cr)` 被抬高到 `cr/in`；本机没有触发面。
3. **原生路径确认是死代码**：qodercli 1.1.97 的 187.7 MB 二进制里 `current_usage` 出现 **0 次**；内嵌 payload 文档（offset ≈152,060,000）的 `context_window` 只有 `total_input_tokens`、`context_window_size`、`used_percentage`、`remaining_percentage`，没有 `current_usage`。

命令与输出：

```
$ find ~/.qoder/projects -name '*.jsonl' | wc -l
12
$ python3 /tmp/qc_scan.py
files 12 assistant usage entries 665 usable 665 cr>0 659 zero in+cr 0
heuristic: inp>=cr -> includes-cache: 665   inp<cr -> fallback: 0
ratio-verified: 658  includes: 658  excludes: 0  unknown: 0
MISJUDGED (heuristic says includes but ratio says input excludes): 0
reverse (heuristic says excludes but ratio says includes): 0
examples:
  ('9980ebb8-ba2', 25394, 20416, 0, 0.025394, 1000000, 'includes', True)
  ('cba6d76b-729', 25633, 23488, 0, 0.025633, 1000000, 'includes', True)
```

验证口径：`context_usage_ratio` 已知等于 `input_tokens / 窗口`。样例 `in=25633, cr=23488, ratio=0.025633`：`0.025633×1e6 = 25633`（含缓存），不是 `25633+23488=49121`（不含缓存）。全量 658 条同向，0 条反向。

**误判样例（条件构造，非本机数据）**：若某条 usage 为 `input=1000, cache_read=800, cache_creation=0` 且真实语义是不含缓存（真值 CH = 800/1800 = 44.44%，命中率 <50%），`inp >= cr` 会判成含缓存，显示 `CH80.00%`。本机 0 条此类记录。

qodercli 原生路径取证：

```
$ Q=/usr/local/Caskroom/qodercli/1.1.97/qodercli
$ grep -abo 'current_usage' "$Q" | wc -l
0
$ dd if="$Q" bs=1 skip=152060000 count=1600 | strings -n 4     # 内嵌 payload 文档
     "context_window": {
       "total_input_tokens": number,   // Input tokens of the most recent request, i.e. how much context is currently in use (NOT a session total)
       "context_window_size": number,
       "used_percentage": number | null,
       "remaining_percentage": number | null
     },
```

因此 `wren-qc.py` 的原生 `current_usage` 分支在 1.1.97 上不可达；它把 `input+read+write` 当分母且优先于 transcript 的反向公式（证据文件 §4.1）目前只是死代码风险，不是现网偏差。

## oc

**结论先行**

1. **`session.tokens` 是会话累计，不是末条 assistant**：研究文档明确写 `api.state.session.get(id).tokens`（会话聚合）；真机录屏样本 `↑390K ↓12K | R5.5M CH93.41%` 里的 `R5.5M` 只可能是会话累计（单条请求的 cache read 不会到 5.5M）。
2. **wren-oc 的 CH 直接拿会话累计算**：适配层把 `session.tokens.input / output / cache.read / cache.write` 原样传给排版核心；核心用 `cacheRead/(input+cacheRead+cacheWrite)` 计算。这与 cc/qc/pi/agy 的「末次请求」口径不一致，也与仓库 README 的 oc 行「末条 assistant」矛盾。
3. 影响：oc 显示的是**会话累计命中率**；会话越长、历史缓存越多，它与「当前请求命中率」的差可能越大（与另外四宿主不可直接横向比较）。本机没有 opencode 真实会话数据，无法给出数值对照，只能以代码与实录样本定性。

取数位置：

| 文件:行 | 内容 |
|---|---|
| `zoo-scripts/wren/wren-oc.tsx:238-241` | `inputTokens: session?.tokens?.input ?? 0`；`outputTokens: session?.tokens?.output ?? 0`；`cacheRead: session?.tokens?.cache?.read ?? 0`；`cacheWrite: session?.tokens?.cache?.write ?? 0` |
| `zoo-scripts/wren/wren-oc.tsx:254` | `return buildLines(snapshot());`（把上述累计值送进纯函数） |
| `zoo-scripts/wren/wren-oc.ts:299-304` | `const inTok = _n(i.inputTokens), outTok = _n(i.outputTokens), rcTok = _n(i.cacheRead); … rcTok / (inTok + rcTok + _n(i.cacheWrite))` → `CHxx.xx%` |
| `.ai_task/wren/wren-opencode-research.md:50-51` | 数据源表：`↑in ↓out` = `session.get(id).tokens`（会话聚合）；`R / CH` = 同 `tokens.cache.read/write` |
| `.ai_task/wren/wren-opencode-research.md:61` | 真实库字段：`tokens:{total,input,output,reasoning,cache:{read,write}}` |
| `.ai_task/wren/wren-opencode-research.md:134` | 真机渲染样本：`↑390K ↓12K | R5.5M CH93.41%` |

结论：oc 的 CH 口径是**会话累计**，与其余四宿主的末次请求口径不同；修复方向要么改取末条有效 assistant（与四宿主统一），要么在 README/UI 明确标注 oc 是累计口径。本机无 opencode 会话，端到端数值对拍留待有数据时补。

## 同会话多口径对照表

方法：每个宿主抽 2–3 个真实会话，用仓库里的 payload 实渲染（`NO_COLOR=1 COLUMNS=200`，`WREN_CACHE_DIR` 指向 `/tmp/ch05/cache`，cc/qc/agy 喂 `transcript_path`，pi 用同款 TUI stub harness、`WIDTH=200`）；「末次有效」= 最后一条 usage 非零的 assistant；qc 的真值按 qoder 语义 `cr/input`，其余按 `cr/(input+cr+cw)`；`cr/(cr+cw)` 用末次有效请求算。

| 宿主 / 会话 | 现行显示 | 末次有效真值 | 会话累计（in / out / R） | cr/(cr+cw) | 末次 cr=0 |
|---|---|---|---|---|---|
| cc cli-zoo `2cb1a068` | **CH99.93%** | 99.9277%（in=630 cr=870336 cw=0） | 原始 81.7M / 6.2M / 2841.3M → 去重 37.8M / 2.4M / 1500.3M | 100.00% | 隐藏 |
| cc skill-vault `b689a251` | **CH99.89%** | 99.8891%（524 / 471936 / 0） | 70.8M / 8.3M / 3576.3M → 27.6M / 3.2M / 1558.2M | 100.00% | 隐藏 |
| cc obsidian `f3f56801` | **CH99.82%** | 99.8193%（901 / 497664 / 0） | 117.5M / 7.9M / 4410.2M → 52.3M / 3.2M / 1924.3M | 100.00% | 隐藏 |
| qc `cba6d76b` | **CH99.52%** | 99.5246%（439401 / 437312，`cr/in`） | 120.8M / 226K / 117.7M | 100.00% | 隐藏 |
| qc `e2999e9c` | **CH98.98%** | 98.9834%（267746 / 265024） | 25.5M / 126K / 23.7M | 100.00% | 隐藏 |
| qc `bcc8b00f` | **CH88.24%** | 88.2442%（26472 / 23360） | 51.9K / 127 / 43.8K | 100.00% | 隐藏 |
| agy `0a49782b` | **CH97.45%** | 97.4487%（3421 / 130670） | 2.4M / 437K / 74.8M | 100.00% | 隐藏 |
| agy `20486495` | **CH99.55%** | 99.5488%（2125 / 468862） | 1.1M / 172K / 28.6M | 100.00% | 隐藏 |
| agy `c831f130` | **CH98.25%** | 98.2543%（3670 / 206564） | 220K / 49K / 3.6M | 100.00% | 隐藏 |
| pi `pi-kit 12-34-23` | **CH99.70%** | 99.6990%（1532 / 507520） | 24.3M / 890K / 658.3M | 100.00% | 隐藏 |
| pi `pi-kit 11-47-00` | **none**（末条 aborted 零 usage） | 99.9868%（88 / 664128） | 34.4M / 1.1M / 938.7M | 100.00% | 隐藏（被零条目覆盖） |
| pi `ai_code 12-05` | **none** | —（唯一 assistant cr=0） | 13K / 3 / 0 | — | **实测隐藏**（cr=0） |

- 12 行里 10 行的「显示 = 末次有效真值」（误差 <0.005）；2 行不显示：pi 的 aborted 零 usage 覆盖 last、pi 新会话 cr=0（后者是设计）。
- 「末次 cr=0」四宿主统一**隐藏**（代码守卫 `ch_cache > 0` / `cr > 0`），没有宿主显示 CH0.00%；表中 pi 最后一行是实测证据。
- oc 无本机数据：按 CH-04 代码结论，它用 `session.tokens`（会话累计）算 `CH=read/(input+read+write)`，若填入此表，其「现行显示」对应的是累计列而非末次列。

### 已核实的两项

**部署副本与仓库 HEAD**：四个副本逐字节相同（`cmp -s` 全部 SAME）：`~/.claude/wren-cc` ↔ `wren-cc.py`、`~/.qoder/wren-qc.py`、`~/.gemini/antigravity-cli/wren-agy.py`、`~/.pi/agent/extensions/wren-pi.ts`。也就是说人看到的数值来自与 HEAD 一致的代码，不是旧副本。

**`~/.cache/wren` 样本**：92 个文件。最旧 3 个是**无宿主前缀**的旧格式（2026-09-19 / 09-26 / 09-28，文件名 `14c3267fdc0451ca.json` 等）：字段为 `offset / path / input_t / output_t / cache_r / cache_w / last_prompt_tokens / last_cache_r / compactions / effort / first_ts / post_tokens / triggers`，其中 2 个缺 `ttft_ms`/`turn_user_ts`（更老的 schema），1 个已有（过渡期）。最新 3 个是 `cc-*.json`（2026-12-06 12:39），字段多 `ttft_ms` / `turn_user_ts`。**所有抽查文件都没有 `schema_ver`**，也没有与现行公式冲突的旧口径字段；风险是这些旧键名（无前缀、缺字段）仍会被读取，未来加 `schema_ver` 时需要一次全量重算/清扫。

## 对 A、B、C、D 的回答

**A. 人认为正确的值是什么？——本机数据无法唯一反推；本文件给出可判定的三种口径，建议裁定「末次有效请求」。**
证据：`cc` 的宿主原生 `current_usage` 被静态证实就是「最后一条有效 assistant 的 usage」（见「## cc」④），`agy` 的 README/字段表、`pi`/`qc` 的 transcript 末次也都指向末次请求；唯一例外是 `oc` 用会话累计（见「## oc」）。判定方法（不依赖人的主观预期）：同一条请求同时取宿主原生 `current_usage`（cc 有、qc 无、agy 待真机）与 transcript 末条，按 `cr/(in+cr+cw)` 对账；本文件的对照表已经在 cc/qc/agy/pi 上做了这一步，10/12 行显示=末次真值。

**B. 哪些场景显示值会偏离真值？** 结论：偏离只发生在五类可枚举场景，且多数是「隐藏」而非「错误数值」。
1. `cc`：末条是 `<synthetic>` 零 usage（4/144 会话，见「## cc」②）——原生路径会跳过、transcript 回退会隐藏；
2. `cc`：累计口径未按 `message.id` 去重（2.0–2.5×，见「## cc」①）——只影响 `↑in/↓out/R`，末次 CH 不变；若改累计口径则 CH 同步被放大；
3. `pi`：末条 aborted/error 零 usage 覆盖 `last`（131 会话，其中 42 个本可显示 CH，见「## pi」②）；
4. `oc`：用会话累计算 CH（见「## oc」），与其余四宿主不可横向比较；
5. `agy`：原生 `current_usage.input_tokens` 是否含缓存未静态证实（见「## agy 原生」②）——若含，原生路径会把缓存双算，99% 显示成 ~50%。
另：`qc` 的 `inp >= cr` 启发式在本机 0 误判（见「## qc」①），`cache_read=0` 时四宿主统一隐藏（D）。

**C. qc 的原生路径删掉还是改对？——删除。**
证据：qodercli 1.1.97 的 187.7 MB 二进制里 `current_usage` 出现 **0 次**，内嵌 payload 文档的 `context_window` 只有 `total_input_tokens` / `context_window_size` / `used_percentage` / `remaining_percentage`（见「## qc」③）；该分支不可达，且公式与 qoder「input 含缓存」语义相反。若未来某版本新增该字段，应按 `cr/input`（含缓存口径）实现，不能保留 `in+cr+cw` 分母。

**D. `cache_read == 0` 时隐藏 CH、以及 60 列 pane 里被折叠，算不算「不准」？——不算数值错误，是显示策略/布局预算，建议 G1.5 单独裁定。**
证据：所有宿主都要求 `cr > 0` 才显示（见各节代码位置：cc `ch_cache>0`、pi `tok(cacheRead)>0`、oc `rcTok>0`、agy/qc 同构）；表中 pi 新会话 `cr=0` 实测显示 `none`。60 列折叠是宽档梯子主动丢段（证据文件 §3），不是算错。两者是否需要改（例如 `cr=0` 显示 `CH0.00%`、窄档常显 CH）属于产品口径与布局，需人拍板，超出本次「口径对账」的自动判定范围。
