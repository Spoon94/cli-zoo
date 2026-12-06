# wren 整体优化一轮（2026-12-06）

## 需求说明
<!-- 协调者写。人于 2026-12-06 下达：「除了修复完问题，还需要整体对wren进行一轮优化，完成后切分支，提交PR」，以此为准。 -->
- 目标：在不改变两行输出契约、不回退运行时预算的前提下，修掉 wren 已核实的数值与健壮性问题，并让 CH 在用户常用的 60 列左右的 pane 里可见。
- 范围内：(1) cc 的累计账本按 `message.id` 去重；(2) 56 到 65 列区间里 CH 被折叠掉的问题，方案由架构师定；(3) cc 与 qc 的 git 子进程整树回收与到期兜底；(4) 性能、可扩展性、僵尸进程、CPU 与内存约束：修复不回退运行时预算，大 transcript 不引发 CPU 或内存异常增长；(5) cc 与 qc 的负时长守卫与缓存字段校验；(6) 安装器为 cc 与 qc 提供 pyenv shim 绕行；(7) 用例书表格的竖线转义，以及 T77、T78 的重复定义；(8) 更新 README、INSTALL 等文档，新增仓库的 AGENTS.md，CLAUDE.md 引用它。
- 范围外：CH 自身的口径（目标一已裁定）；启动耗时微优化（实测已近地板）；宿主或模型代理自身的行为；宽窄两档以外的版式改版。
- 约束：payload 保持 Python 3.8 以上兼容，安装器保持 bash 3.2 可用；版式阈值是用户此前裁定的，第 (2) 项若有可见变化，必须在 PR 描述里单列；README 文字改动要同步 `docs/` 下的四张 SVG；性能与资源约束须可验证（大 transcript 的 CPU 时间、内存峰值、僵尸进程计数）。
- 已定事项：证据文件 `/tmp/hao-handoff/goal2-evidence.md`（开工时移到状态文件同目录）；目标一的 G1.5 裁定，即 CH 取最近一次有效请求，缓存未命中的显示规则见目标一状态文件。
- 工作目录与分支：目标一提 PR 之后，从 `fix/wren-cache-hit-rate` 拉出 `perf/wren-optimize-round`，worktree `~/Code/.worktrees/wren-optimize-round`；状态文件 `docs/superpowers/plans/2026-12-06-wren-optimize-round.md`。

## 协作规则
<!-- 开工后不改。hao 的调用方式、团队名单、等待方式、各角色的补充规则，见下文“等待与超时” -->

编队 `compact`：协调者兼技术负责人 flint（`wC:p6`），架构师 north（`wC:p1J`，agy），工作者 anvil（`wC:pF`）。
`hao` 指 `python3 ~/.claude/skills/hao/scripts/hao`。

```text
等待（所有要等别人的角色都适用）：
1. 派活：hao ask <对方pane> "<任务>" --mode file --max-lines <N> --timeout <T> --json，记下返回的 shortid。
2. 紧接着在后台运行：hao wait <对方pane> --token <shortid> --mode file --timeout <T> --json，然后结束本轮；
   后台命令返回后再继续（Claude Code 里用 Bash 工具的 run_in_background）。
3. 返回里 status=done 时，对方的答复全文在 tail。exit 4 是超时：用 herdr pane read <对方pane>
   看对方屏幕，再决定下一步，不要直接重派。
4. 不要在前台等待超过 100 秒；不要用 --wake。
5. 对端上报用 hao done --summary，不需要 token：done 会按 HERDR_PANE_ID 找该 pane 上最新的 running 任务。
给技术负责人：派给工作者用 --max-lines 20，超时用任务卡上写的秒数；交付门禁要在工作目录里自己重跑
   验收命令，看 git status --porcelain 和 git diff --stat，不采信交付单里的自我评价；不通过就写一张新任务卡
   退回，写明哪条标准没过、观察到的与期望的各是什么；同一个任务退回两次，停下来向协调者报告；
   全部通过后把任务表的状态改为 done，回复协调者“清单执行完毕”，附送审单（结论 / 证据 / 风险 /
   拿不准，12 行以内）。
给架构师和评审角色：所有回复不超过 15 行，结论先行；裁决只有两种：通过，或退回 + 缺口清单
   （引用验收标准的编号）。
```

## 方案与验收标准
<!-- 架构师 north 写；协调者 flint 按目标一执行中的新发现补了两条，见任务清单 OP-04 与 OP-08 -->
### 设计

在基于目标一分支 `fix/wren-cache-hit-rate` 拉出的 `perf/wren-optimize-round` 上，分六项做定向优化，不改 CH 口径、不破两行契约与运行时预算：

#### 1. 56–65 列区间 CH 可见（重点设计 #1）

**方案比选**（以实测 60–61 列真机 pane `wC:p6`/`wC:pF`/`wG:p1` 为基准，宽档不含 TTFT 含 CH 需 63–67 格，T80 在 65/60 列均已丢掉 CH）：

| 候选方案 | 60–61 列实测效果 | 结论与理由 |
|---|---|---|
| **A. 提高窄档阈值至 `≤ 65`（宽 ≥ 66 / 窄 ≤ 65）** | 60 列落入窄档（预算 55 格），典型行 2 宽 46–52 格，**CH (`◈`) 与 TTFT (`⏱`) 同时可见** | **选定**。严守「不做宽窄以外版式改版」约束；cc/qc/agy/pi 各改 1 个常量，零新排版分支与维护负担 |
| B. 紧凑数字格式（`≥1000M` 用 `B`） | `R2800.2M→R2.8B` 最多省 3 格，对 `R938.7M`/`R253.8M` 省 0 格 | **不选**。缺口 5–10 格，无法救回 CH |
| C. 调整宽档折叠顺序（先缩模型名再丢 CH） | `GLM-5.4 · glm · max` 缩思考省 0 格；56–59 列左段已占 49 格，强截模型名破铁律 | **不选**。破坏「模型·思考不可丢」与宽档 `TTFT→CH→CP` 梯子契约 |
| D. 宽档内加一档紧凑形态（实质中档） | 可保 `R` 与 CH | **不选**。违反范围外约束，并在 Python/TS 四侧引入第三套排版与双倍测试成本 |

**落地与同步清单**：
- **代码**：`wren-cc.py:568`、`wren-qc.py:620`、`wren-agy.py:1186`、`wren-pi.ts:305` 统一将 `<= 55` 改为 `<= 65`（`wren-qc.py` 仍受 `WREN_QC_NARROW=1` 开关控制）。
- **测试（`.test_scripts/wren-test.sh` + `.test_task/wren-test.md`）**：更新既有宽窄边界断言 `T73`、`T80`（宽档同构段改为 `90/81/80/70/66`）、`T107`、`T108`（宽边界 `56→66`）、`T109`（`55→65`）、`T146`、`T157`，并新增 `[opt-narrow-65]` 守门用例（覆盖 60/65 列进窄档保 CH、66 列进宽档）。
- **文档与四张 SVG**：同步 `README.md`（L70）、`README.zh-CN.md`（L70）、`zoo-scripts/wren/README.md` 阈值说明；同步 `docs/wren-preview.svg`、`docs/wren-preview.zh-CN.svg`（`56/55 → 66/65` 并补充 60 列多 pane 说明），并逐张核对 `docs/wren-card.svg`、`docs/wren-card.zh-CN.svg` 文案一致性。

#### 2. 安装器将 pyenv shim 绕行推广到 cc 与 qc（重点设计 #2）

- **函数复用与泛化（bash 3.2 兼容，遵守 T189 `${var}` 规则）**：直接复用 `shq()`、`resolve_target()`；将 `agy_is_binary`、`agy_py_sane`、`agy_pick_python`、`agy_sl_cmd` 泛化为 `py_is_binary()`、`py_sane <cand> <need_setitimer>`（仅 `agy` 校验 `hasattr(signal, "setitimer")`，`cc`/`qc` 只校验 Python ≥ 3.8 + 标准库）、`pick_python <label> <want> <need_setitimer>` 与 `build_sl_cmd <py> <script>`。`cmd_install()` 预检阶段对 cc/qc/agy 先算 `SL_CMD` 再 `write_statusline check`，保持零半装副作用。
- **环境变量**：新增统一变量 `WREN_PYTHON`（默认 `auto`；`off` 用裸路径；绝对路径指定解释器）。向后兼容 `WREN_AGY_PYTHON`：仅 `agy` 侧优先级 `WREN_AGY_PYTHON`（非空） ＞ `WREN_PYTHON` ＞ `auto`；`cc`/`qc` 读 `WREN_PYTHON`。不新增分宿主变量。
- **卸载匹配放宽**：`clear_statusline()` 拆清两层语义——**`command` 匹配放宽**（全等 `cur == cmd` 或单引号完整路径串 `quoted in cur`）对 cc/qc/agy 三宿主统一启用；**`enabled: true` 清理**仍严格限定在 `agy_mode` 下，用户自定义命令（T18/T64/T161）保持 `left alone`。
- **需改显式关闭的既有用例**：11 条直接断言裸路径的既有用例显式加 `WREN_PYTHON=off`——cc 侧 `T06 / T09 / T33 / T37 / T81 / T102 / T110 / T112`，qc 侧 `T60 / T65 / T66 / T102 / T110 / T112`（agy 侧 `T160 / T163 / T182` 保留 `WREN_AGY_PYTHON=off` 守向后兼容）；新增 `[opt-shim-bypass]` 用例在假 shim PATH 下覆盖 cc/qc 的 `auto`/`off`/指定路径/坏路径回落/片段卸载及 `WREN_AGY_PYTHON` 优先覆盖。

#### 3. 其余四项定向修复

- **cc 累计账本按 `message.id` 去重**：在 `wren-cc.py` 的 `st` 中维护有界滑动表 `seen_msgs`（最近 64 个 `msg_id -> [in, out, cr, cw]`）。遇同 `msg_id` 做**差量替换**（先减旧值再加新值），全等重复行净增 0，流式半条后补完整 usage 时自动收敛最终值；无 `message.id` 的合成条目照常累加保既有测试兼容；递增 `wren-cc.py` 的 `schema_ver` 触发旧缓存自动全量重算。
- **cc 与 qc 的 git 整树回收与到期兜底**：移植 `wren-agy.py` 的 `_GIT` / `_kill_git()`（`killpg` + reap）/ `_git_child_setup(timeout)`（`alarm(int(timeout)+1)` + Linux `PR_SET_PDEATHSIG`）/ `sh(args, timeout=3)`（`Popen` + `start_new_session=True`）及顶层 `SIGTERM`/`SIGHUP`/`SIGINT` 清树退出（屏蔽重入、不留孤儿）；保留 `timeout=3`，不加 agy 的 3s 看门狗。
- **cc 与 qc 的负时长守卫与缓存字段净化**：`first_ts` 推算时长仅在有限且 `age >= 0` 时渲染（对齐 `wren-agy.py:1118-1122`）；移植 `_sanitize_state()` 净化 token 整数与有限时间戳，防毒缓存崩溃或渲染 `2.0`。
- **用例书清理**：修 `.test_task/wren-test.md` 中 T47/T54/T56/T70/T77/T78/T83/T84 等未转义 `|` 为 `\|`，合并消除第 109–110 行与第 118–119 行重复的 `T77`/`T78` 定义，并同步新用例条目与总数。

### 验收标准

- **AC1（cc 累计去重与缓存自迁移，机检）**：同 `message.id` 重复行不放大、流式更新收敛终值、无 id 条目兼容、旧 `schema_ver` 缓存自动重算。验证命令：`WREN_TEST_RES_FILE=/tmp/wren-opt-res.md bash .test_scripts/wren-test.sh && grep -qE '^\| T[0-9]+ \| PASS \|.*\[opt-cc-dedup\]' /tmp/wren-opt-res.md`（exit 0）。
- **AC2（56–65 列 CH 可见与阈值同步，机检）**：cc/pi/agy（及 `WREN_QC_NARROW=1` 的 qc）在 60/65 列进窄档显示 CH，66 列进宽档；T73/T80/T107–T109/T146/T157 同步通过。验证命令：`WREN_TEST_RES_FILE=/tmp/wren-opt-res.md bash .test_scripts/wren-test.sh && grep -qE '^\| T[0-9]+ \| PASS \|.*\[opt-narrow-65\]' /tmp/wren-opt-res.md`（exit 0）。
- **AC3（cc/qc git 整树回收与到期兜底，机检）**：假 git fork 孙进程在 3s 超时与 `SIGTERM`/`SIGHUP`/`SIGINT` 打断后整树清零、无孤儿，且子进程设 `alarm`。验证命令：`WREN_TEST_RES_FILE=/tmp/wren-opt-res.md bash .test_scripts/wren-test.sh && grep -qE '^\| T[0-9]+ \| PASS \|.*\[opt-git-reap\]' /tmp/wren-opt-res.md`（exit 0）。
- **AC4（cc/qc 负时长守卫与缓存净化，机检）**：未来 `first_ts` 不出负时长；毒缓存（NaN/Inf/负值/float/bool/非数）安全净化为整数且 2 行输出 rc=0。验证命令：`WREN_TEST_RES_FILE=/tmp/wren-opt-res.md bash .test_scripts/wren-test.sh && grep -qE '^\| T[0-9]+ \| PASS \|.*\[opt-cc-qc-defense\]' /tmp/wren-opt-res.md`（exit 0）。
- **AC5（cc/qc shim 绕行、放宽卸载与 bash 3.2 兼容，机检）**：假 shim 下 cc/qc 写入绕行片段、`WREN_PYTHON=off` 退裸路径、`WREN_AGY_PYTHON` 优先覆盖、片段卸载干净且不误删第三方配置、`/bin/bash -n` 与 T189 通过。验证命令：`/bin/bash -n zoo-scripts/wren/wren && WREN_TEST_RES_FILE=/tmp/wren-opt-res.md bash .test_scripts/wren-test.sh && grep -qE '^\| T[0-9]+ \| PASS \|.*\[opt-shim-bypass\]' /tmp/wren-opt-res.md`（exit 0）。
- **AC6（用例书格式与编号唯一性，机检）**：`.test_task/wren-test.md` 全部 `| T<n> |` 行非转义竖线恰为 5 且无重复编号。验证命令：`python3 -c 'import re,pathlib; rows=[l for l in pathlib.Path(".test_task/wren-test.md").read_text().splitlines() if re.match(r"^\| T\d+ \|",l)]; bad=[l[:16] for l in rows if len(re.findall(r"(?<!\\)\|",l))!=5]; ids=[re.match(r"^\| (T\d+) \|",l).group(1) for l in rows]; dup=[x for x in set(ids) if ids.count(x)>1]; assert not bad and not dup, (bad,dup); print("OK",len(rows))'`（exit 0）。
- **AC7（全套回归、Python 3.8 兼容与 CH 对拍零回退，机检）**：全量测试、目标一对拍器均全绿，payload 保持 Python 3.8 语法兼容、两行契约与 agy 3s 墙钟零回退。验证命令：`python3 -c 'import ast,pathlib; [ast.parse(p.read_text(),feature_version=(3,8)) for p in pathlib.Path("zoo-scripts/wren").glob("*.py")]' && WREN_TEST_RES_FILE=/tmp/wren-opt-res.md bash .test_scripts/wren-test.sh && python3 .test_scripts/wren-ch-verify.py --fixtures && python3 .test_scripts/wren-ch-verify.py --live`（exit 0，FAIL=0）。
- **AC8（改动受控且不碰宿主真实配置，机检）**：diff 仅含预期仓库路径，未触碰 `$HOME` 真实宿主配置。验证命令：`git status --porcelain && git diff --stat fix/wren-cache-hit-rate...HEAD`。
- **AC9（文档、四张 SVG、AGENTS.md 与 PR 版式单列说明，人工判定）**：`README.md`、`README.zh-CN.md`、`zoo-scripts/wren/README.md` 与 `docs/wren-{preview,card}{,.zh-CN}.svg` 与代码逐字一致；新增 `AGENTS.md`（仓库结构、测试命令、性能与资源约束、贡献指南），`CLAUDE.md` 引用它；PR 描述单列「56–65 列切入窄档」的可见变化与回退方式。判官：**技术负责人 flint + 架构师 north**（门禁 **G2**），最终版式认可由**人**在 **G3** 判。
- **AC10（性能与资源约束，机检）**：大 transcript（≥50MB）下 **cc / qc / agy 三宿主**（pi/oc 是进程内插件，无 transcript 文件冷热扫路径，豁免）的内存峰值不超过输入大小的 2 倍；有缓存时热扫 CPU 时间（user+sys）不超过冷扫的 20%；git 超时或信号打断后无僵尸进程；交付单附测量方法与数据。agy 的 `SCAN_BUDGET_S=1.0` 单帧扫不完 50MB，必须先收敛到 `offset == file_size` 再测热扫。验证命令：`python3 .test_scripts/wren-perf-bench.py`（exit 0），判官：**技术负责人 flint**。
- **AC11（冷扫断点续扫与内存绝对上界，机检，裁定 D11）**：cc 与 qc 冷扫大 transcript（100 MiB）时，每帧限时 1 秒、每帧都被取消的条件下，若干帧内 offset 单调推进到文件末尾，中断不留进度丢失；全程峰值内存不超过 40 MiB；每帧恰好两行、rc=0、stderr 为空；遇到超过 8 MiB 的单行整行跳过、累计跳过 64 MiB 停止。跨帧去重与单帧全扫逐字一致。验证命令：`python3 .test_scripts/wren-perf-bench.py`（exit 0，含断点续扫组）与 `python3 .test_scripts/wren-ch-verify.py --live`（exit 0）。

### 风险

1. **【可见版式变化 · PR 单列】窄档阈值由 `≤ 55` 提高到 `≤ 65`**：56–65 列（含用户常用的 60–61 列 pane）将由宽档切入窄档——获得 `◈CH` 与 `⏱TTFT` 常显，代价是不再显示 `R`（缓存读取量）、`CP`、行 1 时长，且 `ctx%` 换为四分位图标+整数；极长模型名+思考（≥24 格）在 60 列（实绘 55 格）仍可能触发窄档丢 CH；`qc` 因宿主无宽度通道默认不切窄档。**必须在 PR 描述中单列对比截图/示例与回退方式（改回 1 行常量即可恢复 55）**，由人在 G3 决定是否采纳。
2. **cc 去重后数字骤降的观感变化**：本会话 `↑in` 将从 ~81M 降至 ~38M（去重真实值），PR 描述需明示为修复 2.16× 重复累加而非丢数据；滑动表容量 64 对乱序超过 64 条的重复 `message.id` 不再回溯（本机实测 100% 连续，风险极低）。
3. **cc/qc 信号处理与 `preexec_fn`**：`cc`/`qc` 为单线程脚本，`preexec_fn` 安全；需确保 `SIGTERM`/`SIGHUP` 兜底不破坏 `BrokenPipeError` 静默退出（T119 等断管守门）。
4. **shim 绕行片段对非标准 shell/宿主的风险**：Claude Code 与 qodercli 经 `sh -c` 执行 `statusLine.command`，`[ -x '...' ] && exec ...` 为 POSIX 内建，但若某版本宿主不再经 shell 执行而直接 `execve` 会失效；须用 `WREN_PYTHON=off` 作为逃生通道并在 README 说明。

### 不做

- 不修改目标一已裁定的 CH 计算公式、`cr == 0` 规则与 agy `transcript_path` 映射。
- 不做宽/窄两档以外的第三档（中档）版式改版，不修改宽档既有 `TTFT → CH → CP` 折叠顺序，不引入 `B` 单位改写全局数字格式。
- 不做 3–5ms 级别的启动微优化（证据 §7 实测已近地板），不补 opencode 真机数据。
- 不改任何宿主真实配置，不在脚本或测试中自动向 `$HOME` 执行 `wren install`。

### 门禁计划

| 门 | 时机 | 裁决者 | 放行条件 |
|---|---|---|---|
| **G1（方案门）** | 目标一提 PR 后，基于本方案拆解任务清单并提交 | 架构师 north | 任务清单全覆盖 AC1–AC11、可追溯、完成条件可执行、依赖无倒置且方案无歧义 |
| **G2（交付门）** | 全部任务卡完成后、提 PR 前 | 技术负责人 flint 重跑验收集 + 架构师 north 终审 | 过 AC1–AC11；diff 干净、零测试回退、PR 草稿已单列 56–65 列版式变化 |
| **G3（PR / 真机验收门）** | 提 PR 后 | **人** | 审阅 PR（重点确认 56–65 列切入窄档的版式取舍），自行 `wren install` 后真机验收 |

## 任务清单
<!-- 技术负责人写。不超过 12 张卡，每张 20 行以内 -->
| 编号 | 目标 | 范围 | 验收引用 | 状态 | 分支 | 退回次数 |
|---|---|---|---|---|---|---|
| OP-01 | 用例书清理：竖线转义、T77 与 T78 的重复定义 | .test_task/wren-test.md | AC6 | 完成 | perf/wren-optimize-round | 0 |
| OP-02 | cc 累计账本按 message.id 去重，并递增缓存版本 | wren-cc.py、wren-test.sh | AC1 | 完成 | perf/wren-optimize-round | 0 |
| OP-03 | cc 与 qc 的 git 子进程整树回收与到期兜底 | wren-cc.py、wren-qc.py、wren-test.sh | AC3 | 完成 | perf/wren-optimize-round | 0 |
| OP-04 | cc 与 qc 的负时长守卫与缓存字段净化 | wren-cc.py、wren-qc.py、wren-test.sh | AC4 | 完成 | perf/wren-optimize-round | 0 |
| OP-05 | 窄档阈值由 ≤55 提到 ≤65 | 四个 payload、wren-test.sh | AC2 | 完成 | perf/wren-optimize-round | 0 |
| OP-06 | 安装器把 pyenv shim 绕行推广到 cc 与 qc | zoo-scripts/wren/wren、wren-test.sh | AC5 | 完成 | perf/wren-optimize-round | 0 |
| OP-07 | 文档与四张 SVG 同步，新增 AGENTS.md 与 CLAUDE.md 引用 | README.md、README.zh-CN.md、zoo-scripts/wren/README.md、docs/*.svg、AGENTS.md、CLAUDE.md、INSTALL.md | AC9 | 待派 | perf/wren-optimize-round | 完成 | perf/wren-optimize-round | 0 |
| OP-08 | 全量回归、突变测试与验收命令汇总 | 只跑命令并写交付单，另可修测试脚本里的缺陷 | AC7 AC8 | 待派 | perf/wren-optimize-round | 完成 | perf/wren-optimize-round | 0 |
| OP-09 | 性能与资源约束验证：大 transcript 的 CPU、内存、僵尸进程 | 只跑测量并写交付单，不改 payload | AC10 | 待派 | perf/wren-optimize-round | 0 |
| OP-10 | cc 与 qc 的冷扫断点续扫与单行上限（裁定 D11） | wren-cc.py、wren-qc.py、wren-perf-bench.py、wren-ch-verify.py、wren-test.sh | AC11 | 待派 | perf/wren-optimize-round | 完成 | perf/wren-optimize-round | 0 1 |
| OP-11 | 文档同步：扫描预算、单行上限、信号兜底推广到 cc 与 qc | AGENTS.md、zoo-scripts/wren/README.md、docs/testing.md | AC9 | 完成 | perf/wren-optimize-round | 0 |
| OP-12 | 终审收口：north 的 5 个放行条件 | README、AGENTS.md、基准脚本注释、T153 阈值、MAX_SKIP 注释、过时备注 | AC9 | 待派 | perf/wren-optimize-round | 0 |

依赖：严格串行 OP-01 → OP-02 → … → OP-09 → OP-10。OP-10 在 OP-09 之后，它要改 OP-09 的基准脚本。OP-02、OP-03、OP-04、OP-05 都改 wren-cc.py，OP-02 到 OP-06 都改 wren-test.sh，并行会互相踩。OP-09 只跑测量，放在最后。
所有卡的工作目录与分支：`~/Code/.worktrees/wren-optimize-round`，`perf/wren-optimize-round`。
新增用例从 T202 起编号（T198 到 T201 已被目标一占用）；交付单里的「回执」除了分支、commit SHA、干净工作区，还要写出 AC 命令里要 grep 的标记名。
基线：目标一完成后的分支 `fix/wren-cache-hit-rate`，套件 201 条，对拍器离线 47 例、本机 24 例。每张卡交付时对拍器的两个模式都必须仍然通过。

### OP-01 用例书清理
- 目标：`.test_task/wren-test.md` 的表格能正确渲染，用例编号唯一。
- 要做的：① 把 T47、T54、T56、T70、T77、T78、T83、T84 等行里未转义的 `|` 改成 `\|`，以 AC6 的命令找出全部，不止这 8 行；② T77 与 T78 各有两份定义（第 109 与 118 行附近），对照 `wren-test.sh` 里这两条用例的真实行为，各保留一份准确的，删掉另一份。
- 完成条件：AC6 的命令 exit 0。
- 禁止：不改测试脚本、payload 与用例总数。
- 超时：600 秒。

### OP-02 cc 累计账本去重
- 目标：`wren-cc.py` 的 `↑in ↓out R` 不再被同一条 assistant 消息的重复落盘放大。
- 要做的：在 `scan_transcript` 的状态里维护一张有界滑动表（最近 64 个 `message.id` 对应的 in、out、cr、cw）。遇到同一个 `message.id` 时做差量替换：先减去旧值再加上新值。完全相同的重复行净增 0；流式半条之后补全 usage 时自动收敛到最终值。没有 `message.id` 的合成条目照常累加，保持既有用例通过。递增 `wren-cc.py` 的 `SCHEMA_VER`（1→2），旧缓存自动全量重算。`last_*` 的更新规则不变。`seen_msgs` 加入 `ZERO_STATE` 时必须深拷贝（`dict(ZERO_STATE)` 会共享可变默认对象）。**同步更新 T201 与对拍器的 cc `missing-field` 夹具**：`schema_ver` 升为 2，并补全 `seen_msgs` 字段（只缺 `last_cache_w`），否则版本不匹配会拦截、守卫变死测试。
- 完成条件：AC1 的命令 exit 0，即整套测试通过，且结果文件里有带 `[opt-cc-dedup]` 标记的 PASS 用例。新用例覆盖：重复行不放大；流式更新收敛终值；无 id 条目照常累加；旧 `schema_ver` 缓存自动重算。
- 禁止：不改其它 payload；`agy` 与 `qc` 没有这个问题，不要动它们。
- 超时：1800 秒。

### OP-03 cc 与 qc 的 git 整树回收
- 目标：git 超时或被信号打断后不留孤儿进程。
- 要做的：把 `wren-agy.py` 的 `_GIT`、`_kill_git()`、`_git_child_setup(timeout)`、`sh(args, timeout=3)` 移植到 `wren-cc.py` 与 `wren-qc.py`，并加上顶层的 SIGTERM、SIGHUP、SIGINT 处理：屏蔽重入、清树、静默退出。保留 `timeout=3`，不加 agy 的 3 秒看门狗。
- 完成条件：AC3 的命令 exit 0。新用例 `[opt-git-reap]`：假 git fork 出带标记的孙进程，在超时与三种信号打断后整树清零、无孤儿，且子进程设了 alarm。
- 约束：`BrokenPipeError` 的静默退出不能被破坏：直接验证 cc/qc 断管静默退出（`| true` / `>&-`，rc=0、stderr 空）；`_on_signal` 必须 `_block_signals() → _kill_git() → os._exit(0)`，不接管 `SIGPIPE`。保持 Python 3.8 语法兼容；bash 3.2 规则照旧。
- 超时：1800 秒。

### OP-04 cc 与 qc 的负时长守卫与缓存净化
- 目标：对未来时间戳不渲染负时长；毒缓存不崩溃、不渲染 `2.0` 这种小数 token。
- 要做的：时长只在有限且 `age >= 0` 时渲染，对齐 `wren-agy.py` 的做法；移植 `_sanitize_state()`。`wren-cc.py` 与 `wren-qc.py` 里窗口判定 `isinstance(_win, int)` 补上排除 bool（`wren-agy.py` 已排，目标一的裁定 D9e 转来）。`wren-qc.py` 的 ctx% 整数兜底分支补上钳到 100（目标一 CH-12 的门禁记录转来）。两者的改动会让旧缓存的状态字段被重新净化，若需要则递增 `SCHEMA_VER`。
- 完成条件：AC4 的命令 exit 0。新用例 `[opt-cc-qc-defense]`：未来 `first_ts` 不出负时长；毒缓存（NaN、Infinity、负值、float、bool、非数）被净化为整数，两行输出 rc=0；`context_window_size` 为 `true` 时不当作窗口；qc 的 `used_percentage` 为 150 时 ctx% 不超过 100%。
- 超时：1800 秒。

### OP-05 窄档阈值由 ≤55 提到 ≤65
- 目标：56 到 65 列的 pane 进入窄档，CH 与 TTFT 常显。
- 要做的：① `wren-cc.py`、`wren-qc.py`、`wren-agy.py`、`wren-pi.ts` 里的窄档判定由 `<= 55` 改为 `<= 65`；qc 仍受 `WREN_QC_NARROW=1` 开关控制。② 同步既有边界用例：T73、T80（宽档的同构段改用 90、81、80、70、66 列）、T107、T108（宽边界由 56 改为 66）、T109（由 55 改为 65）、T146、T157。③ 新增 `[opt-narrow-65]`：cc、pi、agy 以及开了开关的 qc 在 60 列与 65 列进窄档并显示 CH，66 列进宽档。
- 完成条件：AC2 的命令 exit 0。
- 约束：这是可见的版式变化，只改阈值这一个常量，不要顺带改折叠顺序或数字格式；文档与 SVG 由 OP-07 处理，本卡不碰。
- 超时：1800 秒。

### OP-06 安装器把 shim 绕行推广到 cc 与 qc
- 目标：pyenv 机器上 cc 与 qc 的状态栏不再为 shim 多付 0.7 到 1.0 秒。
- 要做的：① 把 `agy_is_binary`、`agy_py_sane`、`agy_pick_python`、`agy_sl_cmd` 泛化为 `py_is_binary()`、`py_sane <cand> <need_setitimer>`（只有 agy 校验 `setitimer`，cc 与 qc 只校验 Python 3.8 以上与标准库）、`pick_python <label> <want> <need_setitimer>`、`build_sl_cmd <py> <script>`，继续复用 `shq()` 与 `resolve_target()`。② 新增统一环境变量 `WREN_PYTHON`：默认 `auto`，`off` 用裸路径，绝对路径指定解释器。agy 侧 `WREN_AGY_PYTHON` 非空时优先于 `WREN_PYTHON`，保持向后兼容；cc 与 qc 读 `WREN_PYTHON`。③ `cmd_install` 对 cc、qc、agy 都先算出 command 再做预检，保持没有半装状态。④ `clear_statusline` 的 `command` 匹配对 cc、qc、agy 三宿主统一放宽（全等，或单引号完整路径串出现）；`enabled: true` 的清理仍只在 agy 模式下做，用户自定义命令保持 `left alone`。⑤ 11 条断言裸路径的既有用例显式加 `WREN_PYTHON=off`：cc 侧 T06、T09、T33、T37、T81、T102、T110、T112，qc 侧 T60、T65、T66、T102、T110、T112。⑥ 新增 `[opt-shim-bypass]`：假 shim 的 PATH 下 cc 与 qc 写入绕行片段；`WREN_PYTHON=off` 退回裸路径；`WREN_AGY_PYTHON` 优先覆盖；片段能被卸载干净且不误删第三方配置；坏路径回落。
- 完成条件：AC5 的命令 exit 0，含 `/bin/bash -n zoo-scripts/wren/wren` 与 T189。
- 约束：bash 3.2 可用；遵守 T189（变量后紧跟非 ASCII 字符时写 `${var}`，不在 `$'…'` 里用 `\u`）；不改任何宿主真实配置；usage 文本补上 `WREN_PYTHON`。
- 超时：1800 秒。

### OP-07 文档、四张 SVG 与 AGENTS.md
- 目标：文档与代码逐字一致，仓库新增 AGENTS.md 并由 CLAUDE.md 引用。
- 要做的：① `README.md` 与 `README.zh-CN.md` 里的阈值说明由「宽 ≥56、窄 ≤55」改为「宽 ≥66、窄 ≤65」，两份保持互译；`zoo-scripts/wren/README.md` 同步。② `docs/wren-preview.svg` 与 `docs/wren-preview.zh-CN.svg` 里的 56 与 55 改为 66 与 65，并补一句 60 列多 pane 的说明；逐张核对 `docs/wren-card.svg` 与 `docs/wren-card.zh-CN.svg` 的文案。③ `zoo-scripts/wren/README.md` 另补三处：cc 的 `↑in ↓out R` 现在按 `message.id` 去重；cc 与 qc 的 git 子进程整树回收与信号清树；环境变量表加 `WREN_PYTHON`。④ 新增 `AGENTS.md`：仓库结构、wren 五宿主架构、测试命令、性能与资源约束（大 transcript 的预算、僵尸进程回收、CPU 与内存上限）、贡献指南。⑤ 新增 `CLAUDE.md`，内容只有一行「本仓库的代理指南见 [AGENTS.md](AGENTS.md)。」⑥ `INSTALL.md` 补记 `WREN_PYTHON` 与测试总数。
- 完成条件（人工判断）：四张 SVG 用 `qlmanage -t -s 1600` 渲染成 PNG 看过，无溢出与重叠；文档没有残留的旧阈值与旧说法；AGENTS.md 与 CLAUDE.md 存在且内容正确。由 flint 与 north 在 G2 判。
- 禁止：不改代码与测试。
- 超时：1800 秒。

### OP-08 全量回归与突变测试
- 目标：把目标二的全部验收命令跑一遍并留下证据。
- 要做的：① 按 AC1 到 AC8 的命令逐条运行，贴出每条的退出码与关键行。② 突变测试：对每个新增用例族各做一次，改坏对应 payload 的核心条件，整套跑下来对应用例必须 FAIL，然后还原。至少覆盖 `[opt-cc-dedup]`（去掉差量替换）、`[opt-narrow-65]`（阈值改回 55）、`[opt-git-reap]`（去掉 `killpg`）、`[opt-cc-qc-defense]`（去掉 `age >= 0`）、`[opt-shim-bypass]`（不写片段）。③ `python3 .test_scripts/wren-ch-verify.py` 的两个模式也要通过，证明 CH 与 ctx% 的口径零回退。④ 排查 T188（agy 慢 git 0.3s）的抖动：目标一执行中它在高负载下红过一次（dt=1.58，git 被 1.5s 软超时杀掉），单独复跑通过。分清是测试的时序余量不足，还是 `wren-agy.py` 的软超时逻辑有问题；只改测试侧的余量或等待方式，不动实现的超时常数，结论与证据写进交付单。
- 完成条件：AC7 的命令 exit 0；AC8 的 diff 只落在预期目录；交付单列出每条 AC 命令的退出码与突变结果，以及 T188 的处置。
- 禁止：不得为了让突变通过而改 payload 的非核心逻辑；还原后 `git status --porcelain` 为空。
- 超时：1800 秒。

### OP-09 性能与资源约束验证
- 目标：证明修复后的 wren 在大 transcript 下不引发 CPU 猛增、内存异常增长或僵尸进程。范围是 **cc / qc / agy 三宿主**（pi/oc 是进程内插件，无 transcript 文件冷热扫路径，豁免）。
- 要做的：① 构造一个 50MB 以上的合成 cc transcript（含大量重复 `message.id`），测量 `wren-cc.py` 的冷扫与热扫（有缓存）的 CPU 时间（user+sys）、内存峰值（`resource.getrusage`）、以及结束后是否有子进程残留（`ps -eo stat,args` 检查 `Z` 态与标记子进程）。② 对 qc、agy 做同样测量。③ 测量增量扫描：第一次运行后追加 1MB，第二次运行的 CPU 时间应远小于冷扫。④ 验证 git 超时后的进程树清零（OP-03 的用例已覆盖，这里再独立测一次）。⑤ 把测量方法与结果写进交付单，作为 AC10 的证据。
- **agy 的 SCAN_BUDGET_S=1.0 陷阱**：50MB transcript 下单帧扫不完会提前停在 1s。必须先循环跑到 `offset == file_size` 收敛完成（记累计 CPU 与单帧峰值 RSS），再测热扫；或另跑一组 `WREN_AGY_SCAN_BUDGET=5.0` 对照。
- 完成条件：交付单包含 cc、qc、agy 的冷扫/热扫 CPU 时间（user+sys）、内存峰值、僵尸进程计数；大 transcript 下内存峰值不超过输入大小的 2 倍；热扫 CPU 时间不超过冷扫的 20%。测量脚本放进 `.test_scripts/wren-perf-bench.py`（轻量、可复跑），固定生成参数与口径。
- 禁止：不改 payload。
- 超时：1800 秒。

## 执行记录
<!-- 谁裁决谁追加一行 -->
| 时间 | 门 | 结论 | 原因 |
|---|---|---|---|
| 2026-12-06 | G1 | 通过（第 2 次） | 架构师 north：三处缺口（AC10 宿主歧义与 agy 扫描预算、OP-02 的 SCHEMA_VER 递增会让 T201 变死测试、OP-03 断管用例编号笔误）已修，复审通过。非阻塞提示：OP-09 的 RSS 口径用 /usr/bin/time -l 逐次单测；OP-04 的 _sanitize_state 读时净化通常无需递增 SCHEMA_VER；风险 #3 的 T119 字样顺手清 |
| 2026-12-06 | 派活 | 完成 | OP-01 派给工作者 anvil |
| 2026-12-06 | OP-01 交付门 | 通过 | 提交 11df4e2 只改 .test_task/wren-test.md（+5/−7）。AC6 命令 exit 0（201 行、0 个未转义竖线、0 个重复编号）。T77/T78 的短重复定义已删，条件用例表的 ID 改为代码跨度（AC6 只统计主表）。anvil 换了模型（DeepSeek V4.1），额度无限 |
| 2026-12-06 | 派活 | 完成 | OP-02 派给工作者 anvil |
| 2026-12-06 | OP-02 交付门 | 通过 | 提交 0fe7322 改了 9 个文件（wren-cc.py、对拍器夹具、测试脚本、用例书、INSTALL、testing.md、两张 SVG、README T 范围），用例总数 201→202。隔离 worktree 复跑：套件 202/201/0/1，AC1 标记用例 T202 通过，对拍器离线 47 例 0 失败、本机 24 例 0 失败。flint 独立突变：去掉差量替换的减速旧值后，重复 3 行显示 ↑3K ↓300 | R3K（真值 ↑1K ↓100 | R900），T202 变红。SCHEMA_VER 1→2 后 T201 与对拍器 cc missing-field 夹具已同步升级，守卫未变死测试 |
| 2026-12-06 | 派活 | 完成 | OP-03 派给工作者 anvil |
| 2026-12-06 | OP-03 交付门 | 通过 | 提交 0888fb8 改了 9 个文件（wren-cc.py、wren-qc.py 各 +96 行、测试脚本、用例书、INSTALL、testing.md、两张 SVG、README T 范围），用例总数 202→203。隔离 worktree 复跑：套件 203/202/0/1，AC3 标记用例 T203 通过，对拍器离线 47 例 0 失败。flint 独立突变：_kill_git 里去掉 killpg（只杀直接子进程），T203 变红（超时路径 dt=4.09、信号路径仍有残留）。断管验证：cc/qc 的 | true 与 >&- 都是 rc=0、stderr 空。当时信号路径是静默退出零行；OP-10 起改为两行兜底，见裁定 D11 修订 |
| 2026-12-06 | 派活 | 完成 | OP-04 派给工作者 anvil |
| 2026-12-06 | OP-04 交付门 | 通过 | 提交 0198e1e 改了 9 个文件，用例总数 203→204。隔离 worktree 复跑：套件 204/203/0/1，AC4 标记用例 T204 通过，对拍器离线 47 例、本机 24 例都 0 失败，Python 3.8 语法通过。flint 独立突变四个全部确认：去掉 age >= 0，未来 first_ts 渲染出 -1615045m；去掉 _sanitize_state，毒缓存让账本变成 ↑0 ↓0（未突变时是 ↑5 ↓1）；qc 整数兜底不钳，显示 150%/200K；窗口判定不排 bool，显示 100.00%/True。未递增 SCHEMA_VER（读时净化）。post_tokens、compactions、triggers 的毒值没有净化，不参与 CH，异常时走兜底渲染 |
| 2026-12-06 | 派活 | 完成 | OP-05 派给工作者 anvil |
| 2026-12-06 | OP-05 交付门 | 通过 | 提交 44cd1f9 改了 6 个文件（四个 payload 各改一个常量，测试脚本、用例书），用例总数 204→205。隔离 worktree 复跑：套件 205/204/0/1，AC2 标记用例 T205 通过，对拍器离线 47 例 0 失败。flint 独立突变：三个 payload 的阈值分别改回 55，60 列都退回宽档、◈ 图标消失。T80 的 qc 序列由六档缩为五档，T73 的 65 档替代旧的 55 档。wren-cc.py 第 713 行的过时注释转 OP-07 顺手改 |
| 2026-12-06 | 裁定 D10 | 已定 | cc 的 ctx% 统一钳到 [0, 100]，与 qc、agy 及 Claude Code 宿主自身 ATr() 一致（架构师 north 裁定，协调者执行）。联动：wren-cc.py 的 ctx_pct 加钳制；对拍器 ref_ctx 撤销 2f17daf 的 cc 例外、恢复三宿主统一 clamp；套件与对拍器各补一条 cc 1011990/1000000 → 100.00%/1M 的守门用例；OP-07 同步 README。真机风险：该模型名不含 [1m]，若宿主把窗口报成 200000 或缺失，不钳会显示 506.00%/200K。由 OP-06 之后的小卡 OP-06b 承接 |
| 2026-12-06 | 发现 | 已处理 | --live 第一次出现 1 个失败：真实 cc 会话 d83963df 的末次请求是 1,011,990 token（模型 ocg/deepseek-v4.1-flash，1268 次请求里 14 次超过 1M），对拍器强行用 1M 窗口，参考值钳到 100.00，而 wren-cc.py 按 D9「cc 维持现状」不钳，渲染 101.20%。先修对拍器（提交 2f17daf：cc 的参考不钳，与实现一致），--live 恢复 24 例 0 失败。产品层面的问题留给架构师：cc 的 ctx% 是否也该钳到 100 |
| 2026-12-06 | 派活 | 完成 | OP-06 派给工作者 anvil |
| 2026-12-06 | OP-06 交付门 | 通过 | 提交 f6b815d 改了 8 个文件（安装器、测试脚本、用例书、INSTALL、testing.md、两张 SVG、README 的 T 范围），用例总数 205→206。anvil 提交后上下文满了，交付单没写出来，flint 直接核验提交。隔离 worktree 复跑：套件 206/205/0/1，AC5 标记用例 T206 通过，T189（bash 3.2 静态守卫）与 T190（系统 bash 3.2 实跑）通过，/bin/bash -n 通过，对拍器离线 47 例、本机 24 例都 0 失败。四个函数泛化与 WREN_PYTHON、WREN_AGY_PYTHON 的优先级符合方案。flint 的突变验证：第一次把条件写成 [[ -n "$py" && false ]]，在 bash 里为真，突变没生效，T206 不红是正确结果；改用恒假的 (( 0 )) 后突变生效（安装器写出裸路径），整套结果见下一行 |
| 2026-12-06 | OP-06 突变验证 | 通过 | 带着真突变（build_sl_cmd 的条件换成恒假的 (( 0 ))）跑整套：206 条里 4 条变红，T206（本卡守门用例，cc 与 qc 都没写绕行片段）以及 T181、T184、T190（agy 原有的绕行用例，共用同一个函数）。其余 201 条通过，没有误伤。突变只改坏绕行这一件事，红的恰好全是守它的用例 |
| 2026-12-06 | 派活 | 完成 | OP-06b（裁定 D10：cc 的 ctx% 钳到 100）派给工作者 anvil |
| 2026-12-06 | OP-06b 交付门 | 通过 | 提交 7c15414 改了 3 个文件：wren-cc.py 第 658 行加钳制（只此一处），对拍器撤销 2f17daf 的 cc 例外、恢复三宿主统一 clamp 并新增场景 ctx-cc-clamp，套件 T204 补 cc-clamp 子检查，用例总数不变（206）。隔离 worktree 复跑：套件 206/205/0/1，对拍器离线 48 例、本机 24 例都 0 失败，Python 3.8 语法通过。flint 独立突变：去掉钳制后对拍器的 ctx-cc-clamp 显示 101.20 对 100.00 变红，套件 T204 变红（[cc-clamp:↑1.0M ↓10 \| R0 \| 101.20%/1M]），其余 204 条通过 |
| 2026-12-06 | 变基 | 完成 | 人已合并 #14（squash 为 be83ccd）。优化分支原本带着 #14 的 40 个旧提交，直接开 PR 会重复显示。先在隔离副本演练，再对真实分支执行 git rebase --onto origin/main 506b4c5：20 个提交重放到 main 之上，无冲突，变基后的内容与变基前逐字节一致。新基点上的对拍器离线 48 例、本机 24 例都 0 失败 |
| 2026-12-06 | 派活 | 完成 | OP-07 派给工作者 anvil |
| 2026-12-06 | OP-07 交付门 | 通过 | 提交 9bc77ec 改了 11 个文件（两份 README、两份 INSTALL、wren README、docs/testing.md、两张预览 SVG、wren-cc.py 的一行注释），新增 AGENTS.md（89 行）与一行的 CLAUDE.md。flint 逐句对代码：schema_ver（cc 2、qc 与 agy 1）、otter 25 例、wren 206 例、agy 硬墙钟 3.0 秒对宿主约 5.0 秒、缓存默认目录、备份文件名、原子写、WREN_PYTHON 三种取值、WREN_AGY_PYTHON=off 压过 WREN_PYTHON（沙箱实跑确认）、下一编号 T207，全部一致。四张 SVG 用 qlmanage 渲染后逐张看过：阈值 66/65、用例数 206、中英互译一致，无溢出重叠；旧阈值 grep 为空。一处不实由 flint 修正（提交见下）：AGENTS.md 把 agy 独有的单行 8 MiB 与累计 64 MiB 上限写成了所有 transcript 的通则，cc 与 qc 没有这个保护 |
| 2026-12-06 | 派活 | 完成 | OP-08 派给工作者 anvil |
| 2026-12-06 | OP-08 交付门 | 通过 | 提交 1e56920 只动测试脚本里 T188 的夹具（假 git 的延迟 0.3 秒降到 0.05 秒，注释与 PASS 文案同步），实现的超时常数未动，payload 未动。AC1 到 AC8 全部 exit 0；五个突变全部变红（T202 重复行放大、T205 的 60 与 65 列进宽档、T203 孙进程残留、T204 负时长、T206 未写绕行片段），与协调者逐卡所做的结果一致。T188 的结论：测试时序余量不足，不是实现的软超时逻辑有问题（高负载下 3 秒硬墙钟被启动与扫描吃掉，剩余预算落到 0.3 秒以下，假 git 被正常软超时杀掉）。隔离 worktree 复跑：套件 206/205/0/1，T188 稳定通过，AC5 的 bash -n、AC6 的用例书校验、AC7 的 Python 3.8 语法都通过。AC10 的基准脚本当时尚未交付，由 OP-09 承接 |
| 2026-12-06 | 派活 | 完成 | OP-09 派给工作者 anvil |
| 2026-12-06 | OP-09 交付门 | 通过脚本，未放行 | 提交 0bcca13 只新增 .test_scripts/wren-perf-bench.py。flint 在隔离 worktree 复现：50 MiB 下 cc 冷扫 3.33 秒、热扫 0.13 秒、增量 0.20 秒，峰值内存 16 到 18 MiB，热扫与增量不到冷扫的 7%；git 超时与三种信号后的进程树 12 例全部清干净。另测四档大小：cc 冷扫 10 到 100 MiB 峰值内存始终 16.6 到 17.6 MiB，内存有界；但 CPU 线性增长，100 MiB 冷扫 CPU 8.4 秒、墙钟 10.2 秒 |
| 2026-12-06 | 发现 | 成立，转 OP-10 | cc 与 qc 的缓存只在整份 transcript 扫完后才写，循环中途没有保存点。实测 cc 冷扫 114 MiB 在 2 秒与 5 秒处取消，缓存目录为空，进度归零；agy 有 1 秒扫描预算，53 MiB 四帧收敛。Claude Code 官方文档：更新按 300ms 去抖，新触发会取消在跑的命令。本机 46 个 cc 会话里 11 个超过 10 MiB、6 个超过 48 MiB、最大 105 MiB，所以大会话的冷扫会被反复打断，状态栏长时间空白。AC10 没拦住是因为判据只测了跑完的情形。另测超长单行：50 MiB 揉成一条巨行时 cc 与 qc 峰值内存 219 MiB（拆成正常行是 17 MiB），它们没有 agy 的单行上限；本机真实 transcript 最长单行 1.3 MiB，不是现实风险 |
| 2026-12-06 | 裁定 D11 | 已定 | 新增 OP-10：cc 与 qc 加扫描预算，默认 1.0 秒，与 agy 一致；到点即停并落盘，下一帧从断点续扫；不升 SCHEMA_VER。收敛前 last_* 暂滞后，接受、不隐藏（与 agy 一致，真机上 CH 与 ctx% 优先读原生字段）。四处回归防护并入：跨帧 message.id 去重加守门用例；缓存临时文件名带 os.getpid() 防并发互踩，热扫无新字节时跳过写盘；补 MAX_LINE 8 MiB 与 MAX_SKIP 64 MiB；内存判据改为绝对上界 40 MiB（协调者原拟的「2 倍单帧处理量」在低预算下小于 Python 17 MiB 基线，会恒假红）。对拍器 --live 的收敛轮数由 15 放宽到 30。测试变量 WREN_CC_SCAN_BUDGET 与 WREN_QC_SCAN_BUDGET 钳 [0.01, 5.0]。架构师 north 裁定 |
| 2026-12-06 | 记录 | 弃用 | OP-09 基准里 agy 的对照组把扫描预算设成 5 秒、硬墙钟抬到 4 秒，预算比墙钟长，帧数随负载漂移（anvil 跑出 1 帧 CPU 2.6 秒，flint 跑出 3 帧 CPU 8.0 秒）。这是协调者写卡片时的疏漏，该组数字不作结论引用。按 D11 改为预算 2.0 秒、墙钟 4.0 秒，由 OP-10 落实 |
| 2026-12-06 | 派活 | 完成 | OP-10 派给工作者 anvil |
| 2026-12-06 | OP-10 交付门 | 退回（第 1 次） | 提交 74f7178 改了 13 个文件。实现本身通过核验：flint 逐帧实测，取消间隔 1.2 秒以上时每帧稳定推进约 10%，进度不再归零；跨帧去重、巨行跳过、临时文件名带进程号都在。没过的是默认预算：anvil 把基准的测试预算从 1.0 调到 0.8 才通过，并在交付单写明默认值在同样时序下 offset 恒 0，这是测试迁就实现。flint 用本机真实触发密度核算：Claude Code 按 300 毫秒去抖，46 个会话去抖后仍分开的触发 60264 个，预算 1.0 秒时单帧 1.14 秒、80.3% 的帧能写完、近两成白跑；人造最坏情形（每 1.0 秒准时取消）cc 与 qc 各 40 帧 offset 全为 0 |
| 2026-12-06 | 更正 | 记录 | flint 第一轮测量把「取消间隔 1.2 到 2.0 秒」的几档误判成只跑 1 帧就卡住。复查后是测量脚本在某一帧未被取消时就退出了循环，又把没到末尾标成卡住；实际那些帧都是正常退出并推进的。更正后的结论见上一行 |
| 2026-12-06 | 裁定 D11 修订 | 已定 | 默认扫描预算由 1.0 秒改为 0.3 秒：单帧 0.44 秒，94.5% 的帧能写完，100 MiB 约 42 帧收敛，总 CPU 约 14.8 秒。协调者原倾向 0.2 秒，架构师指出每帧约 0.14 秒的固定开销在 62 帧下合计 8.7 秒，反超扫描本体，总 CPU 升到 17.3 秒，故取 0.3 秒这个拐点。agy 维持 1.0 秒：缺少 agy 的真实触发密度数据，且硬墙钟、git 超时、扫描预算是联合验证过的耦合值。基准必须在默认预算下通过，不许靠调小测试预算凑绿；对拍器 run_py_host 的收敛上限由 30 放宽到 80。接受 cc 与 qc 被信号打断时输出两行兜底：与 agy 及 AGENTS.md 的两行契约一致，清树顺序未变；T203 的信号路径不断言行数，故套件未变红。附两项核对：兜底不查 git（满足）、异常捕获用 BaseException |
| 2026-12-06 | 核对 | 一半满足 | 兜底函数 _emit_signal_fallback 不查 git，满足。三处 try 捕的是 except Exception，不是裁定要的 except BaseException。flint 实测四种组合（stdout 开着或已被宿主关闭，cc 与 qc 各来一次 SIGTERM）：都是 rc=0、stderr 零字节，没有泄漏，BrokenPipeError 属于 Exception 被第一个 try 接住。所以改 BaseException 是防御性加固而非修 bug，按裁定执行 |
| 2026-12-06 | 派活 | 完成 | OP-10 第 1 次退回卡派给工作者 anvil |
| 2026-12-06 | OP-10 交付门 | 通过（第 1 次退回的处理） | 提交 1d7ab71 改了 5 个文件、22 行，正好是退回卡的三处：cc 与 qc 的 SCAN_BUDGET_S 由 1.0 改 0.3（常量与文档字符串同步），基准的 resume 组去掉预算环境变量、改用默认配置，兜底函数三处异常捕获改为 BaseException，对拍器 run_py_host 的收敛上限由 30 放宽到 80，T203 的注释更新而断言未动；断点续扫、单行上限、去重的逻辑一行没动。flint 在隔离 worktree 复核，启动时未设任何 WREN_ 变量：基准通过，冷扫 50 MiB 分 12 帧（cc）与 11 帧（qc）收敛，resume 组 100 MiB 在每帧被取消的条件下 cc 23 帧、qc 20 帧到文件末尾，峰值内存 21 到 22 MiB，giant 组峰值由 219 MiB 降到 36 MiB，git 清树 12 例通过且信号路径两行；对拍器离线 48 例、本机 24 例都 0 失败，本机样本里包含最大的 105 MiB 会话 f3f56801，在 80 帧内收敛；套件 207/206/0/1，T203 与 T207 通过 |
| 2026-12-06 | 对比 | 证据 | 修复前后直接对比，同一脚本、同样条件（69 MiB，宿主每 1 秒取消一次，默认配置），只换代码版本：修复前的 main 上 cc 冷扫 120 帧全部被取消，offset 始终为 0，每帧零行输出、返回码 -15，121 秒后仍未扫完；修复后 19 帧收敛到 100%，每帧两行、返回码 0，8.5 秒扫完。这是本轮优化最直接的证据 |
| 2026-12-06 | 派活 | 完成 | OP-11（文档同步）派给工作者 anvil |
| 2026-12-06 | OP-11 交付门 | 通过 | 提交 8e32ea8 只改 3 个文档（AGENTS.md、wren README、docs/testing.md），没有碰代码与测试。flint 逐句对代码：三宿主的扫描预算默认值（cc 与 qc 0.3 秒、agy 1.0 秒）、单行 8 MiB 与累计 64 MiB、三个预算覆盖变量的钳制范围与回落值、信号两行兜底、基准的判据，全部一致；AGENTS.md 里「cc 与 qc 没有单行上限」的旧说法已删。README 里没有「cc 与 qc 静默退出」的说法，三处「静默」说的都是别的事，未误改。一处不准确由 flint 修正（提交见下）：AGENTS.md 把信号兜底写成了不加限定的总则，读起来像五个宿主都有信号处理，实际只有 cc、qc、agy 这三个外部命令有，pi 与 oc 是进程内插件 |
| 2026-12-06 | 终验收 | 第 1 轮，套件 1 条红 | 提交 2a8e482，相对 origin/main 共 35 个提交、23 个文件。通过的有：AC5 的 bash -n、AC6 的用例书（207 行）、AC7 的 Python 3.8 语法、AC8 的改动范围与干净工作区、AC9 的旧阈值与旧说法检查、对拍器离线 48 例与本机 24 例都 0 失败、基准在默认配置下通过（冷扫 cc 12 帧、qc 11 帧；resume 组 cc 23 帧、qc 19 帧到文件末尾，峰值 21 到 22 MiB；giant 组 33 到 34 MiB；git 清树 12 例）、六个标记用例全部 PASS。套件 207/205/1/1，红的是 T153：断言 agy 读到打开的管道时 1.2 秒内返回，实测 1.23 秒 |
| 2026-12-06 | 核查 | 非本轮回退 | T153 的阈值 dt <= 1.2 自 #9 加入 agy 以来无人改过，本轮也没动；wren-agy.py 本轮只改了 OP-05 的窄档阈值一行，与 stdin 超时无关。flint 此前七次隔离核验里这条的实测值在 1.09 到 1.16 秒之间，余量只有 0.04 到 0.11 秒；终验收是紧接一个跑了两分钟的基准之后启动套件的，机器仍在忙，启动慢了约 0.1 秒。单独重跑五次（当时负载 15.6）都是 rc=0、stderr 为空，dt 在 1.13 到 1.17 秒。结论：产品行为正确，是 main 上既有的用例余量偏薄、在瞬时负载下抖动，与 OP-08 处理过的 T188 同类。协调者没有修改这条用例或阈值来让验收变绿；终验收在负载回落后重跑，并把它作为后续项交 north 在终审中知情 |
| 2026-12-06 | 终验收 | 第 2 轮通过 | 提交 f61a56d（只比上一轮多一条执行记录）。在真实负载下重跑：套件 207/206/0/1，T153 实测 1.14 秒，其余全部通过。上一轮失败是紧跟基准后的瞬时尖峰，非产品缺陷。AC1 到 AC11 的验收命令至此全部通过 |
| 2026-12-06 | G2 终审 | 有条件通过 | 架构师 north：核心实现、测试与终验收全部达标。5 个放行条件：① README 的 shim 段补齐 cc/qc 的 WREN_PYTHON 并删掉与代码矛盾的「cc/qc 行为不变」；② AGENTS.md 的用例编号 T207 改 T208；③ 基准脚本的过期注释（对照组 5.0→2.0+硬墙钟 4.0、删「信号静默退出」旧述、信号路径锁两行）；④ 顺手收口：T153 阈值 1.2 放宽到 1.6（不动 wren-agy.py）、MAX_SKIP 注释统一为「单行跳过上限」、T207 注释 1.0→0.3、用例书 T188 的 sleep 0.3→0.05；⑤ PR 描述必含 56–65 列切窄档与回退方式、cc 去重后累计下降说明、69 MiB 前后对比。第 6 条「69 MiB 对比不写进基准固化」采纳（合并后无法与旧 main 对拍，该不变量已由基准的 100 MiB resume 组守住） |
| 2026-12-06 | OP-12 交付门 | 通过 | 提交 33bb9dc（7 文件，+25/−24）与 68d33b5（用例书两行）。四个旧说法 grep 为空（cc/qc 行为不变、T207 onwards、exit silently on signals、<= 1.2）；MAX_SKIP 四处统一为单行跳过上限；基准的对照组改为 2.0 加硬墙钟 4.0、信号路径 want_lines 锁 2；T153 阈值放宽到 1.6 且 wren-agy.py 未动；用例书 T201 的 schema_ver 按宿主取、T204 的钳制同时写 cc 与 qc，与脚本逐字一致；AC6 用例书校验 207 行通过 |
| 2026-12-06 | G2 复核 | 放行 | 架构师 north 复核这两个提交：放行条件 1 到 4 全部落实，无新问题，G2 通过。开 PR 时按条件 5 写齐描述即可进入 G3 |
| 2026-12-06 | 提 PR | 完成 | PR #15 https://github.com/Spoon94/cli-zoo/pull/15，相对 main 共 40 个提交、23 个文件。目标二完成，等人在 G3 审阅（重点确认 56 到 65 列切窄档的版式取舍），合并后由人执行 wren install |
| 2026-12-06 | 备注 | 环境 | 排查负载来源时发现机器上有八个名为 yes 的孤儿进程（PID 41898、41899、41900、41902、41904、41907、41908、41909），自 20:23:48 起各吃满一个核，是负载约 16 的主要来源，与本目标无关，协调者未动它们，已告知人。等待负载回落的命令本身写法有误，在负载未降时就判定已回落，已如实记录 |
