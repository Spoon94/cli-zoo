# 证据：wren 整体优化一轮（协调者 flint，2026-12-06）

只读核查，在本机真实数据上完成；没有改动任何代码或宿主配置。行号以分支 `fix/wren-cache-hit-rate`（基于 main `4f207cf`）为准。

## 1. cc 的累计账本被重复落盘放大 2.0 到 2.5 倍

- Claude Code 的 transcript 把同一条 assistant 消息按内容块多次落盘，每行都带同一份 usage。`wren-cc.py` 的 `accumulate()`（约 300 到 323 行）逐行累加 `input_t`、`output_t`、`cache_r`、`cache_w`，不按 `message.id` 去重。
- 实测：本会话 `↑in` 是去重值的 2.16 倍，`↓out` 2.53 倍，`R` 1.87 倍；另 3 个会话 1.87 到 2.58 倍；全量 144 个文件是 2.24 倍。屏幕上显示 `↑81.2M`，实际是 37.6M。
- 只影响累计账本，不影响 CH（取末次请求）。
- qc 与 pi 没有这个问题：qc 的 478 条 usage 每条 `request_id` 与 `message.id` 都不同；pi 的 3 个会话 assistant 消息 id 无重复。

## 2. 60 列左右的 pane 里 CH 看不到

- 用户的标准布局是每个 pane 60 到 61 列（`wC:t1`、`wG:t1` 实测）。
- 宽档从 56 列起用（`wren-cc.py:568` 的 `narrow = term_w <= 55`）。宽档的折叠顺序是 TTFT → CH → CP，行 2 放不下就先丢 TTFT 再丢 CH，模型名不缩。
- 实测 5 个在用 pane（60 到 61 列），**没有一个显示 CH**：

```
wC:p6 (cc)  ↑81.6M ↓6.1M | R2800.2M | 83.73%/1M | GLM-5.4 · glm · …
wC:pF (cc)  ↑5.7M ↓743K | R253.8M | 60.17%/1M | DeepSeek V4.1 Fla…
wG:p1 (pi)  ↑34.4M ↓1.1M | R938.7M | 66.47%/1M | GLM-5.4 · glm · max
```

- 窄档（不超过 55 列）反而带着 CH（`◈`）与 TTFT（`⏱`），在 60 列下是放得下的。
- 这是版式层面的可见行为变化，阈值与折叠顺序是用户此前裁定过的（README「宽 ≥ 56；窄 ≤ 55」），改动必须在 PR 里单列说明。

## 3. cc 与 qc 的 git 子进程没有整树回收

- `wren-cc.py:76` 与 `wren-qc.py:91` 仍是 `subprocess.run(args, capture_output=True, text=True, timeout=3)`：超时只杀直接子进程，包装脚本 fork 出的子孙会留成孤儿；也没有到期兜底。
- `wren-agy.py` 已有完整做法：`start_new_session` + `killpg`（`_kill_git`）、子进程 `alarm` 兜底（`_git_child_setup`）、Linux `PR_SET_PDEATHSIG`、信号处理里先杀树。
- cc 与 qc 的宿主不会 SIGKILL 状态栏进程，所以这里只影响超时与被打断的情形，频率低于 agy，但同类隐患。

## 4. cc 与 qc 缺少 agy 已有的两项防御

- 负时长：`wren-cc.py` 与 `wren-qc.py` 对未来时间戳没有守卫，可能渲染负的时长；`wren-agy.py` 有 `age >= 0` 才显示。
- 缓存字段类型校验：`wren-agy.py` 有 `_sanitize_state()`（token 类数值取整、毒型归 0、时间戳只认有限数值）；cc 与 qc 没有。

## 5. 安装器只给 agy 绕开 pyenv shim

- `zoo-scripts/wren/wren` 的 `agy_pick_python()` 与 `agy_sl_cmd()` 只服务 agy。cc 与 qc 的 `statusLine.command` 仍是裸路径，靠 `#!/usr/bin/env python3` 起解释器。
- 在 pyenv 机器上 `python3` 是 shim，每次刷新多付 0.7 到 1.0 秒（R9 在报障机器上的实测）。cc 与 qc 不会被宿主杀，但延迟和 CPU 白付。
- 把「优先快解释器、坏了回落」的片段推广到 cc 与 qc，需要同步放宽它们的卸载匹配，并把断言裸路径的既有用例改成显式关闭。

## 6. 用例书的表格有 8 行竖线没转义，且 T77、T78 各有两份定义

- `.test_task/wren-test.md`：198 行用例里 T47、T54、T56、T83、T84、T77、T78、T70 的竖线数不是 5，表格渲染会错列。
- T77 与 T78 在第 109、110 行和第 118、119 行各出现一次，内容不同（一份是「次轮 turn_start 已发、首片未到」，一份是「harness 发两轮」）。

## 7. 已量过、不值得做的

- 启动耗时：`wren-agy.py` 整体 90 毫秒，其中裸解释器 32、主脚本编译 11、import 28；可省的只有 pathlib 与 ctypes 的 3 到 5 毫秒。
- oc 没有本机真实会话，只能靠夹具与研究文档，属于残余风险而不是可做的优化。
