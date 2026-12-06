# 证据：wren 缓存命中率（CH）核查（协调者 flint，2026-12-06）

只读核查，在本机真实数据上完成。没有改动任何代码或宿主配置。CH 的现行定义：**最近一次请求**的
`cache_read / (input + cache_read + cache_creation)`；qc 例外（`input_tokens` 已含缓存，分母用 `input_tokens`）。

## 1. 各宿主 token 字段的真实口径

| 宿主 | 数据来源 | 样例 | 口径 |
|---|---|---|---|
| cc | `~/.claude/projects/-Users-spoon-Code-cli-zoo/*.jsonl` 的 assistant `usage`（6258 条，`in >= cr` 仅 197 条） | in=1790, cr=724288, cw=0 | `input_tokens` 不含缓存 |
| qc | `~/.qoder/projects/-Users-spoon-Code-cli-zoo/cba6d76b-….jsonl`（478 条） | in=439401, cr=437312；`context_usage_ratio = in / 1e6` | `input_tokens` **含**缓存 |
| agy | `~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl` 的 `PLANNER_RESPONSE`（312 条，`in >= cr` 仅 9 条） | in=2099, cr=107983 | `input_tokens` 不含缓存；且 `cr[n+1] ≈ in[n] + cr[n]` |
| pi | `~/.pi/agent/sessions/*/*.jsonl`（3348 条，provider `magpie`，api `openai-compat`） | in=3007, cacheRead=15232, total=18330 | `input` 不含缓存 |
| oc | 本机没有 opencode 数据 | 无 | 未知 |

qodercli 1.1.97 二进制内嵌的 payload 文档：`context_window` 只有 `total_input_tokens`、`total_output_tokens`、
`context_window_size`、`used_percentage`、`remaining_percentage`，**没有 `current_usage`**。

## 2. 端到端：部署中的 payload 读真实 transcript

| 宿主 | 被测脚本 | 显示 | 独立算出的真值 |
|---|---|---|---|
| cc | `~/.claude/wren-cc` | `CH99.75%` | 99.75% |
| qc | `zoo-scripts/wren/wren-qc.py` | `CH99.52%` | 99.52% |
| agy | `~/.gemini/antigravity-cli/wren-agy.py` | `CH98.09%` | 98.09% |
| pi | 未做（需要 pi 的 footer 数据上下文） | 未验证 | 未验证 |

复现：给 payload 喂 `{"transcript_path": "<上表文件>", "model": {"display_name": "m"}}`，
环境 `NO_COLOR=1 COLUMNS=200 WREN_CACHE_DIR=<临时目录>`，取第 2 行的 CH 段；真值取该文件最后一条 usage。

## 3. 人在真实 pane 上看到的（2026-12-06 10:33， pane 宽 60–61 列）

| pane | 宿主 | 第 2 行 |
|---|---|---|
| `wC:p6` | cc | `↑81.2M ↓5.8M \| R2665.8M \| 71.52%/1M \| GLM-5.4 · glm · …`，没有 CH |
| `wC:pF` | cc | `↑4.5M ↓624K \| R185.0M CH99.82% \| 49.74%/1M TTFT 26s \|…` |
| `wG:p1` | pi | `↑34.4M ↓1.1M \| R938.7M \| 66.47%/1M \| GLM-5.4 · glm · max`，没有 CH |
| `wG:p3` | pi | `↑24.3M ↓890K \| R658.3M \| 50.95%/1M \| DeepSeek V4.1 Flas...`，没有 CH |

四个在用的 pane 里三个不显示 CH。按宽档的折叠顺序（TTFT → CH → CP），这是放不下被丢掉的。

## 4. 已发现的代码问题

1. `wren-qc.py` 原生路径：`native_prompt = input + cache_read + cache_creation`，且优先于 transcript。这与 qoder 的口径相反，一旦 payload 带 `current_usage` 就会把约 99% 显示成约 48%。目前是死代码。
2. CH 在 `cache_read == 0` 时不显示（各宿主都有 `ch_cache > 0` 这类守卫）。缓存失效后的第一次请求就是这种情况，例如 agy `12-06T03:33:21 in=96485 cr=0`。
3. CH 在 60 列左右的 pane 里经常被折叠掉（见第 3 节）。

## 5. 人的判断与核查结果的出入

人确认：cc / qc / pi / agy 四个宿主上「数值明显不对」，没有给出具体的显示值与预期值。
但第 2 节显示，在这台机器的真实数据上，cc / qc / agy 的显示值与「最近一次请求」的真值一致。

## 6. 没有验证、需要方案回答的问题

- A. 人认为正确的值是什么？最近一次请求、本轮累计、会话累计，还是与宿主自带显示对账？没有例子之前，方案要给出一个可操作的判定方法。
- B. 哪些场景下显示值会偏离真值？没有覆盖到的有：cc 与 agy 的原生 payload 路径在真实会话里的取值；pi 的端到端显示值；缓存刚失效时的第一次请求；`cache_creation` 很大的请求；并行会话与子代理；流式输出进行中。
- C. qc 的原生路径是删掉还是改对。
- D. `cache_read == 0` 时隐藏 CH，以及在 60 列 pane 里被折叠，算不算「不准」的一部分。

## 7. 现行公式所在位置

- `zoo-scripts/wren/wren-cc.py`：`accumulate()` 约 318–323 行；原生 `current_usage` 约 447–453 行；CH 选择约 522–528 行。
- `zoo-scripts/wren/wren-qc.py`：`accumulate()` 约 335–350 行；原生路径约 498–503 行；CH 选择约 574–579 行。
- `zoo-scripts/wren/wren-agy.py`：`accumulate()`；原生 `current_usage`；CH 选择在同一段。
- `zoo-scripts/wren/wren-pi.ts`：约 412–470 行，数据取自 `ctx.sessionManager.getBranch()` 的最后一条 assistant。
- `zoo-scripts/wren/wren-oc.ts`：约 299–304 行。
