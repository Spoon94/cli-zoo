# 上下文占用（ctx%）取证

协调者 flint，2026-12-06。起因：人反馈「除了缓存命中率，上下文窗口的占用大小也不精确」。
本文只读取证，不改代码。宿主侧公式来自本机已安装版本的静态核对，wren 侧数字来自分支
`fix/wren-cache-hit-rate` 的 payload 实跑。全文不含 PII。

## 结论先行

1. **qc 的 ctx% 没有小数精度。** qodercli 1.1.97 的 `used_percentage` 是 `Math.round(...)` 出来的整数，
   wren-qc 却「原生优先」并格式化成两位小数，所以 qc 的 ctx% 永远是 `NN.00%`。
   真实会话：末次 prompt 26166，窗口 1M，wren 显示 `3.00%/1M`，精确值是 2.62%，相对误差 15%。
   同一份 payload 里有精确的 `total_input_tokens` 与 `context_window_size`，wren 没用。
2. **agy 的 ctx% 与同一行的 CH 不同源。** agy 1.5.13 的 `used_percentage` 由 `total_input_tokens` 算出，
   而 `total_input_tokens` 是宿主自估的上下文量，比 API 上报的末次 prompt 多约 6.4K token。
   真机抓取：第 2 轮 `current_usage` 是 `2173 + 12630 = 14803`（占 1.41%），`total_input_tokens` 是 21165（占 2.02%）。
   wren-agy 原生优先，显示 2.02%；同一行的 CH 用的是 14803 做分母。
3. **cc、pi、oc 的 ctx% 取的是精确值，与宿主自身口径一致。** 两个已知局限：
   cc 的 payload 缺窗口时按模型名猜窗口（本会话真实窗口 1M，会猜成 200K，显示 83.78% 而不是 16.76%），
   但 CC 2.1.318 总是带 `context_window_size`，只有旧版宿主才会走到这条回退；
   pi 在压缩后到下一次回复前显示 `?`，这是 pi 自己的定义。
4. **另一处不准，不属于 ctx%：** cc 的 `↑in ↓out R` 逐行累加，没有按 `message.id` 去重。
   本机 14 个近 14 天的会话里，`↑in` 是去重后真值的 1.70 到 4.10 倍。已在目标二的 OP-02，本次不并入。

## 宿主侧公式（静态取证）

### Claude Code 2.1.318

`/usr/local/Caskroom/claude-code@latest/2.1.318/claude`（bun 单文件，内嵌 JS）：

```js
function Vst(e,n){let r=ATr(e,n);return{
  total_input_tokens:e?e.input_tokens+e.cache_creation_input_tokens+e.cache_read_input_tokens:0,
  total_output_tokens:e?.output_tokens??0,context_window_size:n,current_usage:e,
  used_percentage:r.used,remaining_percentage:r.remaining}}
function ATr(e,n){if(!e)return{used:null,remaining:null};
  let r=e.input_tokens+e.cache_creation_input_tokens+e.cache_read_input_tokens,
      s=Math.round(r/n*100),h=Math.min(100,Math.max(0,s));return{used:h,remaining:100-h}}
```

`current_usage` 是最后一次 API 调用的 usage；`total_input_tokens` 是它三项之和（不含 output）；
`used_percentage` 是取整后的整数。wren-cc 用 `current_usage` 三项之和自算两位小数，比宿主的整数更细，口径相同。
`current_usage` 不含最后一次回复的 output 与其后的工具结果，所以它描述的是「上一次请求」，不是「下一次请求会带的量」；
宿主自己的百分比也是这个含义。

### qodercli 1.1.97

`/usr/local/Caskroom/qodercli/1.1.97/qodercli`（bun 单文件）：

```js
Ve=Tc(fe,ce.getEffectiveContextWindow(fe,_e)),qe=Ee.lastPromptTokenCount,
rt=Ve>0?Math.round(qe/Ve*100):null,ut=rt!==null?100-rt:null,
...totalInputTokens:qe,contextWindowSize:Ve,usedPercentage:rt,remainingPercentage:ut
```

`total_input_tokens` 是末次请求的 prompt token 数（精确值，qoder 的 input 含缓存）；
`used_percentage` 是它除以有效窗口后 `Math.round` 的整数。两者同源，精度不同。

### agy 1.5.13

`/usr/local/Caskroom/antigravity-cli/1.5.13,5999302598852608/antigravity`（Go，符号被 strip）。
pclntab 里有 `GetTotalInputTokens`、`GetContextWindowUsage`、`tokenizer.EstimateTokenCounter`、
`serializers.ByteApproximationTokenCounter` 等符号，赋值算式无法静态读出。以下用真机抓取定论。

真机抓取（2026-12-06 12:26，两轮短消息，payload 与 transcript 同会话对账）：

| 时点 | `current_usage`（API 上报） | 末次 prompt | `total_input_tokens`（宿主） | `used_percentage` | 按 prompt 应为 |
|---|---|---|---|---|---|
| 第 1 轮结束 | in 14687，cr 0，cw 0 | 14687 | 21064 | 2.0088% | 1.4002% |
| 第 2 轮结束 | in 2173，cr 12630，cw 0 | 14803 | 21165 | 2.0185% | 1.4118% |

`used_percentage = total_input_tokens / 1048576 * 100`，是浮点数。
`total_input_tokens` 比 API 上报的 prompt 恒多约 6.4K（6377 与 6362），两轮增量一致（101 对 116），
说明它是宿主对整段上下文的自估量，不是另一次请求的量。

### pi 1.5.2

`@earendil-works/pi-coding-agent/dist/core/agent-session.js`：

```js
const estimate = estimateProjectedContextTokens(projection, branch);
const percent = (estimate.tokens / contextWindow) * 100;
```

`estimate.tokens` 是末条 assistant 的 usage 四项之和（含 output），加上其后消息的估算量；
压缩后没有新的回复时返回 `percent: null`。wren-pi 直接读这个值，与 pi 内置 footer 同口径。

### opencode

末条 `output > 0` 的 assistant 的 `tokens.total` ÷ `limit.context`，与宿主 `usage()` 同口径。本机无真会话。

## 真实会话对照

| 宿主 | 会话 | wren 显示 | 精确值 | 偏差 |
|---|---|---|---|---|
| qc | 近期会话，末次 prompt 26166，窗口 1M | `3.00%/1M` | 2.62% | +0.38 个百分点（相对 +15%） |
| qc | 近期会话，末次 prompt 28650，窗口 1M | `3.00%/1M` | 2.86% | +0.14 个百分点 |
| agy | 真机抓取第 2 轮 | `2.02%/1.0M` | 1.41% | +0.61 个百分点（相对 +43%） |
| cc | 本协调会话，末次 prompt 167565 | `16.76%/1M` | 16.76% | 无（payload 带窗口） |
| cc | 同上，payload 去掉 `context_window` | `83.78%/200K` | 16.76% | 窗口猜错，5 倍 |

qc 的偏差上限是半个百分点：窗口 1M 时是 5000 token，200K 时是 1000 token。

cc 的 `↑in` 放大（14 个近 14 天会话，逐行累加 ÷ 按 `message.id` 去重）：

| 会话 | assistant 行数 | 去重后条数 | `↑in` 逐行 | `↑in` 去重 | 倍数 |
|---|---|---|---|---|---|
| 1 | 6838 | 3828 | 84.1M | 38.7M | 2.17 |
| 2 | 3108 | 1340 | 48.5M | 11.8M | 4.10 |
| 3 | 4524 | 1866 | 53.3M | 18.1M | 2.94 |
| 4 | 223 | 156 | 0.88M | 0.52M | 1.70 |

Claude Code 按消息累加 usage 时会按 `message.id` 去重（二进制里的 `vYo` 用 Set 去重），wren-cc 没有去重。

## wren 现状（分支 fix/wren-cache-hit-rate）

| 宿主 | 代码位置 | 现状 |
|---|---|---|
| cc | `wren-cc.py` 524–534 行 | `current_usage` 三项之和 → `postTokens` → transcript 末次；窗口取 payload，缺失时按模型名里的 `[1m]` 猜 |
| qc | `wren-qc.py` 560–573 行 | 原生 `used_percentage`（整数）优先；缺失才用 `total_input_tokens` 自算 |
| agy | `wren-agy.py` 1160–1168 行 | 原生 `used_percentage` 优先；缺失才用 `current_usage` 三项之和或 transcript 末次 |
| pi | `wren-pi.ts` 450–455 行 | `ctx.getContextUsage().percent`，窗口取 `contextWindow` |
| oc | `wren-oc.tsx` 167–225 行 | 末条 assistant 四项之和 ÷ `limit.context` |

qc 的现有用例把「原生整数优先」钉死了：T48、T49、T80、T107、T108、T109、T121、T124、T125、T150 等，
夹具里的 `used_percentage` 都是整数（22、3、28.42）。

## 需要裁定的问题

- **D9a agy 的 ctx% 取哪个量**：API 上报的末次 prompt（与 CH 同源），还是宿主自估的 `total_input_tokens`。
- **D9b qc 只拿到整数百分比时怎么显示**：照实显示 `23%`，还是补零成 `23.00%`。
- **D9c cc、qc 在 payload 缺窗口时的猜法**：维持按模型名猜并写进文档，还是按「已观测到的最大 prompt」推断窗口下限。
- **D9d cc 的 `↑in ↓out R` 去重**：留在目标二的 OP-02，还是提前并入本目标。
