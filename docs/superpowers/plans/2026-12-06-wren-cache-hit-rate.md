# wren 缓存命中率（CH）口径核查与修正（2026-12-06）

## 需求说明
<!-- 协调者写，人确认。10 行以内：目标 / 范围内 / 范围外 / 约束 / 已定事项 / 工作目录与分支 -->
- 目标：wren 的缓存命中率（CH）在五个宿主上数值可信：每个宿主的公式都与该宿主 token 字段的真实语义一致，并有可复跑的真实数据对拍。
- 范围内：cc / qc / pi / oc / agy 五个 payload 的 CH 计算；CH 的口径定义（最近一次请求 / 会话累计，以人确认为准）；仅在影响 CH 时触及与它共用的数据路径；用真实会话数据验证口径的方法；README 里 CH 口径的说明。
- 范围外：TTFT、时长、cost 等其它指标；宽档 / 窄档的布局改版；宿主自身的缓存策略。
- 约束：两行输出契约与运行时预算不回退；不改任何宿主的真实配置；方案超过 150 行就拆目标。
- 已核实（协调者 2026-12-06 只读核查，证据见同目录 `2026-12-06-wren-cache-hit-rate-evidence.md`）：cc、pi、agy 的 `input_tokens` 不含缓存，qc 的含缓存；部署中的 cc / qc / agy payload 读真实 transcript 的显示值与独立算出的真值一致（99.75% / 99.52% / 98.09%）。qc 的原生路径公式与其口径相反，但 qodercli 1.1.97 的 payload 没有该字段，是死代码。
- 未核实：pi 的端到端显示值；agy 与 cc 的原生 payload 路径在真实会话里的取值。
- 人确认（2026-12-06）：在 cc / qc / pi / agy 四个宿主上「数值明显不对」，未给出具体的显示值与预期值。这与上一条的核查结果有出入，查明出处是本目标要解决的核心问题。
- 需求补充（2026-12-06，人）：「除了缓存命中率，上下文窗口的占用大小也不精确」。范围是行2 的 ctx% 段，取证见同目录 `2026-12-06-wren-cache-hit-rate-ctx.md`，裁定与验收见「G1.5 裁定（修订 2）」与 AC10。cc 的 `↑in ↓out R` 去重仍留在目标二。
- 工作目录与分支：`/Users/spoon/Code/.worktrees/wren-cache-hit-rate`，`fix/wren-cache-hit-rate`（基于 main `4f207cf`）；状态文件即本文件。

## 协作规则
<!-- 开工后不改。hao 的调用方式、团队名单、等待方式、各角色的补充规则，见下文“等待与超时” -->

编队 `compact`：协调者兼技术负责人 flint（`wC:p6`），架构师 north（`wC:p1J`，agy），工作者 anvil（`wC:pF`）。
`hao` 指 `python3 /Users/spoon/.claude/skills/hao/scripts/hao`。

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
<!-- 架构师写。150 行以内：设计 / 验收标准（编号；可机检的带命令，人工判断的写明由谁判）/ 风险 / 不做 / 门禁计划 -->

### 设计

**核心矛盾拆解**：协调者只读核查只覆盖了 cc/qc/agy 的「transcript 回退 + 末次请求」路径，与人确认的「四宿主数值明显不对」之间存在两处已静态实锤的代码缺陷和四层未核查的根因面：

- **已静态实锤的缺陷**：
  1. `wren-oc.tsx:238-241` + `wren-oc.ts:302-305`：实际把 `session.tokens`（**会话累计**）直接拿来算 CH，与 `README.md:228` 声明的「末条 assistant」以及另四个宿主（末次请求）自相矛盾。
  2. `wren-qc.py:500-503`：原生 `current_usage` 路径把 `input+read+write` 当分母且优先于 transcript，与 qoder `input_tokens` 含缓存的语义相反（宿主若输出该字段会把 ~99% 腰斩成 ~49%）；且 `accumulate:349` 的 `inp >= cr` 启发式会在低命中率（<50%）的不含缓存语料上误判。
- **四层待证根因面（阶段一先查清，不靠猜改公式）**：
  - **L1 口径定义分歧**：行 2 左侧 `↑in ↓out | R` 全是**会话累计**，紧邻的 `CH` 却是**末次请求**（常驻 `99.xx%`）且不显示 `W(cache_write)`；同时 `cr == 0`（冷启动/缓存失效首请求）被 `ch_cache > 0` 守卫静默隐藏，屏幕只剩「高命中或消失」。
  - **L2 原生 payload 优先路径未测**：`wren-cc.py:448-453,526` 与 `wren-agy.py:1001-1005,1111` 在 `native_prompt > 0` 时覆盖 transcript；尤其 `wren-agy.py` transcript 读 `cache_read_tokens`（且无 `cache_creation`）、原生路径却读 `cache_read_input_tokens`，真机 `current_usage` 的实际字段名与 `input_tokens` 是否含缓存（Gemini `promptTokenCount` 语义）均未实测。
  - **L3 异常条目与多 provider 语义漂移**：`wren-cc.py:301` 不过滤 `isSidechain`（并行/子代理）、不按 `message.id` 去重（流式多块会重复累计，空 `usage`/报错条目会覆盖 `last_*`）；`wren-pi.ts:418-427` 取 `getBranch()` 末条 assistant，流式进行中/abort/error 的 0-usage 条目直接覆盖 `last`；代理模型（GLM/DeepSeek/`openai-compat`）与原生 API 的 `input` 口径是否一致尚未分层抽样。
  - **L4 部署副本与增量缓存陈旧**：`wren install` 拷副本而非软链，已部署脚本（`~/.claude/wren-cc`、`~/.qoder/wren-qc.py`、`~/.gemini/antigravity-cli/wren-agy.py`、`~/.pi/agent/extensions/wren-pi.ts`）是否落后仓库、`~/.cache/wren/*.json` 是否残留旧口径状态，均未核对。

**两阶段实施架构**：

1. **阶段一 · 只读取证与口径定夺（不改业务代码）**：
   - 核对四宿主已部署文件与仓库 `HEAD` 的差异及 `~/.cache/wren/` 缓存样本；产出诊断报告 `docs/superpowers/plans/2026-12-06-wren-cache-hit-rate-diagnosis.md`。
   - 对本机真实语料按「宿主 × provider/模型 × 场景（常规命中 / `cr=0` 失效首请求 / 高 `cache_creation` / 压缩后 / 并行与子代理 `isSidechain` / 流式进行中与报错条目）」分层抽样：
     - `cc` / `agy`：在不改宿主真实配置的前提下，优先只读静态核查程序包/文档中的 `context_window.current_usage` 字段名与取值，与同会话 transcript 末条对账；确需消耗额度的登录态真机抓取须在 G1.5 经人批准，阶段一不擅自启动宿主会话；
     - `pi`：复用 `.test_scripts/wren-test.sh` 同款 harness 喂真实 `~/.pi/agent/sessions/*/*.jsonl` 跑端到端渲染对拍；
     - `oc`：核对 `.ai_task/wren/wren-opencode-research.md` 实录样本与 `wren-oc.tsx`/`wren-oc.ts` 口径差异。
   - 生成「**同会话多口径对照表**」（cc/qc/pi/agy 各抽 2–3 个真实样本，并排给出：现行显示 / 末次有效请求 / 会话累计去重 / `cr/(cr+cw)`，以及 `cr=0` 显 `CH0.00%` vs 隐藏），提交 **G1.5 口径定夺门**由人一次性拍板。
2. **阶段二 · 五宿主统一修正、缓存自迁移与可复跑对拍（G1.5 通过后执行）**：
   - **统一公式契约**：五个宿主严格执行 G1.5 裁定的单一主口径与 `cr == 0` 行为；各自按实测字段语义构造总输入分母（不含缓存用 `in+cr+cw`，含缓存用 `in`，严禁混算或依赖易误伤低命中率的 `inp >= cr` 启发式），统一钳制 `[0, 100]` 与两位小数半偶舍入。
   - **逐宿主修正点**：
     - `wren-cc.py`：过滤 `isSidechain` 与无有效 `usage` 的占位/报错条目；若 G1.5 裁定末次请求，则不动范围外的 `↑in/↓out/R` 重复累计（仅留后续项）；若裁定会话累计，CH 必须按 `message.id` 去重，且由 G1.5 决定共用账本是否同步去重；按阶段一实测修正或收紧原生 `current_usage` 优先条件。
     - `wren-qc.py`：按阶段一结论处理原生 `current_usage` 死代码（默认删除；若实测有宿主版本输出则改为含缓存口径，绝不保留反向公式）；按 qoder 实测语义替代脆弱启发式。
     - `wren-agy.py`：按阶段一实测对齐原生 `current_usage` 字段名、含/不含缓存语义及 `cache_creation`（如有）；严格保持 `HARD_LIMIT_S=3.0`、看门狗、两行容灾与 `rc=0`。
     - `wren-pi.ts`：扫描 `getBranch()` 跳过无有效 `usage`（流式半条/abort/error）的条目，不覆盖最后有效请求；按阶段一实测校验多 provider 语义。
     - `wren-oc.tsx` + `wren-oc.ts`：按 G1.5 裁定统一数据源（若裁定末次请求，`OcInput` 拆分累计账本字段与末条有效 assistant 的 CH 字段；若裁定会话累计，与四宿主对齐），消除代码与 README 矛盾。
   - **缓存自迁移**：`wren-cc.py` / `wren-qc.py` / `wren-agy.py` 的缓存 JSON 增加整型 `schema_ver`，版本不匹配时自动全量重算并原子覆写，杜绝旧缓存毒化。
   - **agy transcript 路径重映射（增补 #1）**：`wren-agy.py` 新增 `resolve_transcript_path(raw_path, data)`，严格 O(1)，最多 3 到 5 次 `stat`。第 1 级原路径优先：存在且是普通文件直接用；存在但不是普通文件就停止，不触发重映射。第 2 级只在原路径不存在时执行：匹配 `/.gemini/antigravity/brain/` 片段，取后半段并校验不含 `..`，依次在 `$AGY_CONFIG_DIR`、`~/.gemini/antigravity-cli`、脚本同级目录下找 `<base>/brain/<rel>`。第 3 级兜底：`session_id` 或 `conversation_id` 通过白名单 `^[A-Za-z0-9_-]{8,64}$` 后拼同一路径。`scan_transcript()` 以解析后的真实路径算缓存键。依据是协调者的真机抓取：原生 `input_tokens` 不含缓存，但 payload 路径指向不存在的 `~/.gemini/antigravity/`，真实文件在 `~/.gemini/antigravity-cli/`，wren-agy 在真机上一直走回退，`↑in` 取成了上下文占用。
   - **可复跑对拍器与文档**：新增 `.test_scripts/wren-ch-verify.py`（`--fixtures` 离线夹具模式 + `--live` 本机真实会话只读对拍模式），并在 `.test_scripts/wren-test.sh` 增补 T191+ 守门用例；同步更新 `zoo-scripts/wren/README.md` 的 CH 口径说明。

### 验收标准

- **AC1（阶段一诊断闭环，人工判定）**：`docs/superpowers/plans/2026-12-06-wren-cache-hit-rate-diagnosis.md` 完整回答证据文件 §6 四个问题（A/B/C/D），含四宿主部署 diff、cc/agy 原生路径核查、pi 端到端对拍及「同会话多口径对照表」，明确「数值明显不对」的出处。判官：**人 + 架构师 north**，门禁：**G1.5**。
- **AC2（口径与边界裁定落盘，人工判定）**：G1.5 裁定（CH 主口径、`cr == 0` 显示或隐藏、qc 原生路径删或改、60 列折叠维持范围外与否；若采累计口径则含共用 `↑in/↓out/R` 是否同步去重）写入状态文件「执行记录」。判官：**人**，门禁：**G1.5**。
- **AC3（五宿主离线夹具守门，机检）**：离线夹具覆盖 5 宿主 ×（常规命中 / `cr=0` / 高 `cache_creation` / 压缩后 / `isSidechain` 与 0-usage 流式报错 / 原生 payload vs transcript / 旧缓存 `schema_ver` 自迁移 / `[0,100]` 钳制），显示值与独立参考公式误差 `<= 0.01%`。验证命令：`python3 .test_scripts/wren-ch-verify.py --fixtures`（exit 0）。
- **AC4（本机真实会话可复跑对拍，机检）**：只读扫描本机真实 cc/qc/agy/pi 会话，各宿主 payload 实渲染 CH 与独立参考实现误差 `<= 0.01%` 且零未知偏差（oc 无本机真会话时在输出明示跳过并由 AC3 兜底）。验证命令：`python3 .test_scripts/wren-ch-verify.py --live`（exit 0）。
- **AC5（既有契约与运行时预算零回退，机检）**：两行输出、色档、折叠、agy 3s 硬墙钟/容灾及全部既有 + 新增 T191+ 用例全绿。验证命令：`WREN_TEST_RES_FILE=/tmp/wren-ch-test-res.md bash .test_scripts/wren-test.sh`（exit 0，FAIL=0）。
- **AC6（未改宿主真实配置且改动受控，机检）**：仅修改工作树内预期路径（`zoo-scripts/wren/`、`.test_scripts/`、`.test_task/`、`docs/`、`INSTALL.md`、`README.md`、`README.zh-CN.md`、`AGENTS.md`、`CLAUDE.md`），不触碰 `$HOME` 下任何宿主配置。验证命令：`git status --porcelain && git diff --stat main...HEAD`。
- **AC7（README 与实现逐字一致，人工判定）**：`zoo-scripts/wren/README.md` 的五宿主 CH 口径、数据源优先级、`cr == 0` 语义与代码完全一致，并如实注明 oc 缺少本机真会话验证。判官：**技术负责人 flint + 架构师 north**，门禁：**G2**。
- **AC8（真机 pane 观感验收，人工判定）**：G2 后由人自行执行 `wren install` 刷新副本，在 cc/qc/pi/agy 真实会话中确认 CH 数值可信。判官：**人**，门禁：**G3**。
- **AC9（agy transcript 路径失配重映射与脱敏夹具，机检）**：payload 的 `transcript_path` 指向不存在的 `…/.gemini/antigravity/brain/<id>/…` 时，`wren-agy.py` 定位到真实目录（`$AGY_CONFIG_DIR/brain/<id>/…`、`~/.gemini/antigravity-cli/brain/<id>/…` 或脚本同级目录）并正常扫描，输出真实的累计 `↑in/↓out/R`、CH、TTFT 与时长，不再落入 `total_input_tokens` 回退；原路径存在普通文件时优先；原路径存在但不是普通文件、或相对段含 `..` 时拒绝回退（守住 T171）；入库夹具不含真实邮箱与真实家目录路径。验证命令：`python3 .test_scripts/wren-ch-verify.py --fixtures --case agy-path-remap`（exit 0）。
- **AC10（ctx% 取精确值并与 CH 同源，机检）**：cc / qc / agy 的 ctx% 是最近一次有效请求的 prompt token 数 ÷ 窗口大小，两位小数；压缩后到首请求前保留 `postTokens` 回退。qc 的顺序是 `total_input_tokens` → `postTokens` → transcript 末次有效请求 → `used_percentage` 兜底，兜底值是 JSON 整数时显示 `NN%/窗口` 不补零；agy 的顺序是 `current_usage` 三项之和 → transcript 末次有效请求 → `used_percentage` 兜底（窗口未知时不猜）。pi 与 oc 保持各自宿主的口径。验证命令：`python3 .test_scripts/wren-ch-verify.py --fixtures --case ctx-` 与 `python3 .test_scripts/wren-ch-verify.py --live`（都 exit 0，误差 `<= 0.01`）。突变：qc 改回原生优先则 `ctx-qc-exact` 变红，agy 改回原生优先则 `ctx-agy-usage` 变红。

### 风险

1. **同宿主多 provider 口径不一致**：cc/pi 切不同代理或模型（如 GLM/DeepSeek vs Anthropic）时 `input_tokens` 是否含缓存可能翻转；阶段一必须按 provider 分层抽样，避免单一模型误导。
2. **原生 `current_usage` 取样受限**：cc/agy 的实时 stdin payload 无法靠纯离线 transcript 复现；须在不改真实配置的前提下通过文档/二进制 schema 核对或一次性只读抓取验证，禁止凭猜写死字段名。
3. **若改「会话累计」带来的去重与预算风险**：cc/qc 流式多块共享 `message.id`，增量扫描需持久化去重状态；须确保 agy 的 `SCAN_BUDGET_S=1.0` 与流式低内存不退化。
4. **部署副本漂移**：`wren install` 拷副本而非软链，本目标不改真实配置；若 G3 前未重装，真机仍跑旧脚本，交付单须显式提醒由人执行 `wren install`。
5. **opencode 无本机真会话**：oc 只能依据代码、`.ai_task/wren/wren-opencode-research.md` 实录样本与离线夹具验证，真机存在残余风险，须在 README 与送审单标注。

### 不做

- 不修改 TTFT、时长、cost、`↑in`/`↓out` 既有口径（仅在直接影响 CH 且经 G1.5 确认时才触及共用聚合路径）；修复 agy `transcript_path` 失配只修路径解析，不改 TTFT、时长、`↑in` 的计算口径。ctx% 只按修订 2（D9）调整 qc 与 agy 的取值来源，不改版式。
- 不做宽档/窄档布局改版、不调整 60 列折叠顺序（若 G1.5 确认需改折叠，另立新目标）。
- 不改任何宿主真实配置文件，也不在测试或脚本中自动向 `$HOME` 执行 `wren install`。
- 不介入宿主或模型代理自身的 prompt caching 策略。

### 门禁计划

| 门 | 时机 | 裁决者 | 放行条件 |
|---|---|---|---|
| **G1（方案门）** | 方案落盘且技术负责人拆解任务清单后 | 架构师 north | 清单覆盖全部 AC、可追溯、完成条件可执行、依赖无倒置且方案无歧义 |
| **G1.5（口径定夺门）** | 阶段一诊断与多口径对照表完成后、改代码前 | **人**（架构师 north 复核技术完整性） | 过 AC1、AC2；锁定「数值不对」出处与 CH 口径，未过不得改业务代码 |
| **G2（交付门）** | 阶段二、阶段三代码/测试/文档完成后 | 技术负责人 flint 重跑验收集 + 架构师 north 终审 | 过 AC3–AC7、AC9、AC10；diff 干净、零越界改动、零测试回退 |
| **G3（真机验收门）** | G2 通过、人执行 `wren install` 后 | **人** | 过 AC8；cc/qc/pi/agy 真实会话显示值与预期一致 |

## 任务清单
<!-- 技术负责人写。不超过 12 张卡，每张 20 行以内 -->
| 编号 | 目标 | 范围 | 验收引用 | 状态 | 分支 | 退回次数 |
|---|---|---|---|---|---|---|
| CH-01 | cc 深度核查：去重倍数、无效 usage、子代理、原生路径静态核查 | 只读 + diagnosis.md「cc」 | AC1 | 完成 | fix/wren-cache-hit-rate | 0 |
| CH-02 | agy 原生 `current_usage` 的字段名与口径静态核查 | 只读 + diagnosis.md「agy 原生」 | AC1 | 完成 | fix/wren-cache-hit-rate | 0 |
| CH-03 | pi 端到端对拍：真实会话、provider 分层、无效 usage | 只读 + 沙箱副本 + diagnosis.md「pi」 | AC1 | 完成 | fix/wren-cache-hit-rate | 0 |
| CH-04 | qc 启发式误判统计、oc 口径确认 | 只读 + diagnosis.md「qc」「oc」 | AC1 | 完成 | fix/wren-cache-hit-rate | 0 |
| CH-05 | 汇总诊断与同会话多口径对照表 | diagnosis.md | AC1 | 完成 | fix/wren-cache-hit-rate | 0 |
| CH-06 | 对拍器 `.test_scripts/wren-ch-verify.py`（先建，对未修代码应为红） | 只新增对拍器与夹具 | AC3 AC4 AC9（提供命令） | 完成 | fix/wren-cache-hit-rate | 0 |
| CH-07 | 五宿主 CH 统一修正（口径以 G1.5 裁定为准） | zoo-scripts/wren/ 五个 payload | AC4 AC6 AC9 | 完成 | fix/wren-cache-hit-rate | 0 |
| CH-08 | 缓存 `schema_ver` 自迁移 | wren-cc.py / wren-qc.py / wren-agy.py | AC3 AC6 | 完成 | fix/wren-cache-hit-rate | 0 |
| CH-09 | 测试守门 T191+ 与全套回归 | .test_scripts/wren-test.sh、.test_task/、docs 计数 | AC5 | 完成 | fix/wren-cache-hit-rate | 0 2 |
| CH-10 | README 的 CH 口径说明 | zoo-scripts/wren/README.md | AC7 | 完成 | fix/wren-cache-hit-rate | 0 |
| CH-11 | 对拍器扩展：ctx% 的参考实现与场景，补「状态字段齐全」的守卫（先建，对未修代码应为红） | 只动 .test_scripts/wren-ch-verify.py | AC10（提供命令）、AC3 | 完成 | fix/wren-cache-hit-rate | 0 1 |
| CH-12 | qc 与 agy 的 ctx% 改取精确值 | wren-qc.py、wren-agy.py | AC10、AC6 | 完成 | fix/wren-cache-hit-rate | 0 |
| CH-13 | 测试守门：更新钉住旧优先级的断言，新增 T198 起 | .test_scripts/wren-test.sh、.test_task/、docs 计数 | AC5、AC10 | 完成 | fix/wren-cache-hit-rate | 0 |
| CH-14 | README 的 ctx% 说明 | zoo-scripts/wren/README.md | AC7、AC10 | 完成 | fix/wren-cache-hit-rate | 0 |

依赖：CH-01 到 CH-04 互不依赖，都先于 CH-05。阶段二严格串行：CH-06 → CH-07 → CH-08 → CH-09 → CH-10，全部在 G1.5 通过后才开始。阶段三（修订 2）严格串行：CH-10 → CH-11 → CH-12 → CH-13 → CH-14，CH-12 与 CH-13 都改 qc 与 agy 的行为，不能并行。
不派卡的两条：AC2 由协调者在 G1.5 把人的裁定写进「执行记录」；AC8 由人在 G3 验收。
诊断文件：`/Users/spoon/Code/.worktrees/wren-cache-hit-rate/docs/superpowers/plans/2026-12-06-wren-cache-hit-rate-diagnosis.md`（CH-01 到 CH-04 只追加自己的一节）。
所有卡的工作目录与分支：`/Users/spoon/Code/.worktrees/wren-cache-hit-rate`，`fix/wren-cache-hit-rate`。

### CH-01 cc 深度核查
- 目标：用真实 transcript 查清 cc 侧与 CH 有关的全部偏差来源，写入诊断文件的「cc」一节。
- 要做的：① `↑in ↓out R` 逐行累计与按 `message.id` 去重的倍数（本会话已知 2.16 倍），CH 是否受影响；② usage 为空或为 0 的 assistant 条目覆盖末次值的次数与场景；③ 在 `~/.claude/projects/**/*.jsonl` 全量里找 `isSidechain` 条目，统计 CH 取自子代理请求的频率；④ 在 Claude Code 程序包里静态查 `context_window.current_usage` 的构造：字段名、取自哪条 usage、含不含缓存，给出文件与代码位置。
- 完成条件：「cc」一节写完，四项各有命令与输出。由 CH-05 汇总，供人与架构师在 G1.5 判（AC1）。
- 禁止：不改 `zoo-scripts/`；不改宿主配置；不启动 Claude Code 会话。
- 超时：600 秒。

### CH-02 agy 原生路径静态核查
- 目标：查清 agy payload `context_window.current_usage` 的真实字段名与口径，写入诊断文件的「agy 原生」一节。
- 要做的：① 在 agy 程序包里静态查 statusline payload 的构造：字段名、`input_tokens` 是否含缓存、有无 `cache_creation_input_tokens`；② 与 transcript 的 `cache_read_tokens` 对照；③ 静态查不到时，写明一次登录态真实抓取的做法与代价。
- 完成条件：「agy 原生」一节写完，附命令与输出；抓取是否执行留到 G1.5 由人批准。由 CH-05 汇总（AC1）。
- 禁止：不启动 agy；不改配置；不自行抓取。
- 超时：600 秒。

### CH-03 pi 端到端对拍
- 目标：用真实 pi 会话验证 `wren-pi.ts` 实渲染的 CH，写入诊断文件的「pi」一节。
- 要做的：① 参照 `.test_scripts/wren-test.sh` 驱动 `wren-pi.ts` 的 harness，把最近 3 个 `~/.pi/agent/sessions/*/*.jsonl` 复制到沙箱后喂进去，记录显示的 CH 与按最后一条 assistant 独立算出的值；② 统计末条 usage 为 0 或缺失（流式、abort、error）的情况；③ 按 provider 与 model 分层列出 `input` 是否含缓存。
- 完成条件：「pi」一节写完，命令与输出在内。由 CH-05 汇总（AC1）。
- 禁止：只复制真实 session 文件，不读写原件；不改代码。
- 超时：900 秒。

### CH-04 qc 与 oc
- 目标：qc 启发式的误判统计，oc 的口径确认，写入诊断文件的「qc」「oc」两节。
- 要做的：① qc：在 `~/.qoder/projects/*/*.jsonl` 全量上，统计 `inp >= cr` 被判为「含缓存」的请求数，以及 `inp < cr` 走回退公式的请求数；用 `context_usage_ratio`（等于 `input_tokens` 除以窗口大小）逐条验证「含缓存」的判定是否成立，列出被误判的请求（口径不含缓存且命中率低于 50% 时会被误判为含缓存）的数量与样例；② oc：读 `.ai_task/wren/wren-opencode-research.md` 的实录样本，确认 `session.tokens` 是会话累计还是末条，列出 `wren-oc.tsx` 与 `wren-oc.ts` 的取数位置。
- 完成条件：「qc」「oc」两节写完，附命令与输出。由 CH-05 汇总（AC1）。
- 禁止：不改代码；不改配置。
- 超时：600 秒。

### CH-05 汇总诊断与对照表
- 目标：把 CH-01 到 CH-04 的结果汇成「同会话多口径对照表」，逐条回答证据文件第 6 节的 A、B、C、D。
- 要做的：每宿主抽 2 到 3 个真实会话，并排给出：现行显示 / 末次有效请求 / 会话累计（cc 给出去重前后）/ `cr/(cr+cw)` / `cr=0` 时显示 `CH0.00%` 还是隐藏；记入已核实的四宿主部署 diff（cc、qc、agy、pi 与仓库 HEAD 逐字节相同）；记录 `~/.cache/wren` 样本的结构（字段、时间、是否含旧口径状态）。
- 完成条件：诊断文件含对照表并回答完 A、B、C、D。供人与架构师在 G1.5 判（AC1）。
- 禁止：不改代码。
- 超时：600 秒。

### CH-06 对拍器（先建）
- 目标：新建 `.test_scripts/wren-ch-verify.py`，按「G1.5 裁定」一节的口径实现独立参考公式。另含 `--case` 过滤、`agy-path-remap` 场景（夹具从真机抓包提炼，先脱敏：邮箱、家目录路径、会话 UUID 全部替换）与夹具 PII 断言。`--fixtures` 跑离线夹具（5 宿主 × 常规命中 / `cr=0` / 高 `cache_creation` / 压缩后 / `isSidechain` 与 0-usage / 原生 payload 对 transcript / 旧缓存 / `[0,100]` 钳制），`--live` 只读扫描本机 cc、qc、agy、pi 的真实会话。
- 改动范围：只新增对拍器及其夹具数据文件，不动 payload。
- 完成条件：两个模式都能跑完并输出逐例表；对未修正的 payload 运行 `python3 .test_scripts/wren-ch-verify.py --fixtures`，报出的失败例与阶段一诊断的已知缺陷一一对应（此时应为红，退出码非零），输出贴进交付单。`python3 .test_scripts/wren-ch-verify.py --fixtures --case agy-path-remap` 此时也应为红。`--live` 在 agy 上另把真路径改写成 `/.gemini/antigravity/brain/…` 再喂一次。
- 禁止：不改 `zoo-scripts/wren/`；不改宿主配置；`--live` 只读。
- 超时：1800 秒。

### CH-07 五宿主统一修正
- 目标：按 G1.5 裁定修 cc、qc、agy、pi、oc 的 CH：公式、数据源、`cr == 0` 行为。qc 的原生路径删或改，并去掉 `inp >= cr` 启发式；cc 与 pi 跳过无效 usage；oc 对齐；agy 保持 3 秒硬墙钟、看门狗与两行容灾。agy 另加 `resolve_transcript_path()`：原路径优先，原路径不存在时重映射到真实目录，非普通文件与路径穿越拒绝。
- 改动范围：`zoo-scripts/wren/` 的五个 payload。
- 完成条件：`python3 .test_scripts/wren-ch-verify.py --fixtures --case agy-path-remap` 退出码 0（AC9）；`python3 .test_scripts/wren-ch-verify.py --live` 退出码 0（AC4）；`--fixtures` 只剩「旧缓存 `schema_ver` 自迁移」一组失败，由 CH-08 收口；`git status --porcelain` 与 `git diff --stat main...HEAD` 只落在允许的目录（AC6）。
- 超时：1800 秒。

### CH-08 缓存 schema_ver 自迁移
- 目标：`wren-cc.py`、`wren-qc.py`、`wren-agy.py` 的缓存 JSON 增加整型 `schema_ver`，版本不匹配或缺失时全量重算并原子覆写。
- 完成条件：`python3 .test_scripts/wren-ch-verify.py --fixtures` 退出码 0（AC3），`--live` 仍为 0；diff 只落在允许的目录（AC6）。
- 超时：900 秒。

### CH-09 测试守门与回归
- 目标：`wren-test.sh` 增补 T191 起的守门用例，含 agy 路径重映射的 5 类：坏路径重映射、`AGY_CONFIG_DIR` 重定向、原路径优先、非普通文件不回退、路径穿越拒绝；`.test_task/wren-test.md`、`docs/testing.md`、`INSTALL.md`、`docs/*.svg` 的用例数同步。
- 完成条件：`WREN_TEST_RES_FILE=/tmp/wren-ch-test-res.md bash .test_scripts/wren-test.sh` 退出码 0 且 FAIL=0（AC5）；每条新增用例做一次突变测试，把核心条件改坏后必须变红，命令与输出贴进交付单。
- 超时：1800 秒。

### CH-10 README
- 目标：`zoo-scripts/wren/README.md` 写清五宿主的 CH 口径、数据源优先级、`cr == 0` 语义，并注明 oc 没有本机真会话验证。agy 侧数据源表补记 `transcript_path` 失配时的回退规则。
- 完成条件（人工判断）：README 与代码逐字一致，由 flint 与 north 在 G2 判（AC7）。
- 超时：600 秒。

### CH-11 对拍器扩展（先建）
- 目标：对拍器能判断 ctx% 是否取了精确值；补上 CH-09 留下的「状态字段齐全」守卫。
- 要做的：从行2 取 ctx% 数值并写参考实现；`ctx-` 前缀的场景（cc 三条路径、qc 精确值与纯整数兜底与压缩后、agy 原生 usage 与无窗口兜底、pi 与 oc 回归）；`cc`、`qc`、`agy` 各一个 `missing-field` 守卫场景；`--live` 增加 cc / qc / agy 的 ctx 行。
- 完成条件：`python3 .test_scripts/wren-ch-verify.py --fixtures` 退出码 1，失败的恰好是 `ctx-qc-exact` 与 `ctx-agy-usage`；`--fixtures --case missing-field` 三行通过；`--live` 退出码 0。
- 超时：1800 秒。

### CH-12 qc 与 agy 的 ctx% 改取精确值
- 目标：按 D9a、D9b 改 `wren-qc.py` 与 `wren-agy.py`，不动 CH、账本、窗口来源、色档与窄档逻辑。
- 完成条件：`--fixtures` 与 `--live` 都退出码 0；提交只含这两个文件（AC6）；整套测试跑一遍，把失败的用例清单贴进交付单，不改测试。
- 超时：1800 秒。

### CH-13 测试守门（修订 2）
- 目标：更新钉住旧优先级的断言，新增 T198 起的用例。
- 要做的：T49 翻转；T109、T124、T125 改用 `total_input_tokens` 驱动，或去掉 transcript 单测兜底；T121 拆出「没有 token 也没有 transcript」的纯 `used_percentage` 净化断言；复核 T48、T134、T140 与 agy 的 T145 到 T150；新增 qc 精确值、qc 整数兜底不补零、agy 原生 usage 优先、agy 无窗口兜底、三个 `missing-field` 子检查；同步各处计数。
- 完成条件：套件退出码 0 且 FAIL=0（AC5）；每条新增用例做一次突变测试，把核心条件改坏后必须变红，证据贴进交付单。
- 超时：1800 秒。

### CH-14 文档（修订 2）
- 目标：README 的 ctx% 说明与代码逐字一致：五宿主的数据源顺序、整数兜底不补零、窗口缺失时按模型名猜、pi 与 oc 的宿主口径。
- 完成条件（人工判断）：由 flint 与 north 判（AC7、AC10）。
- 超时：900 秒。

### 拆解中发现的问题（G1 退回后已处理）
1. **cc 的累计账本虚高 2.16 倍**：方案已改。末次请求口径下不动范围外的 `↑in ↓out R`，留作后续项；仅当 G1.5 裁定会话累计时才按 `message.id` 去重，并由 G1.5 决定共用账本是否同步去重（已写进 AC2）。
2. **部署副本无漂移**：已核实，由 CH-05 记入诊断文件。
3. **`isSidechain` 尚未在真实数据上证实**：由 CH-01 在全量里找。
4. **G1 的定义**：方案已改为架构师裁决任务清单。
5. **agy 的登录态抓取**：方案已改为须经 G1.5 人批准，CH-02 只做静态核查。
6. **G1 第一次退回的四条缺口**已在本版修订：AC2 注明不派卡；对拍器提到 CH-06 并写明串行依赖；阶段二每张卡补了完成条件；CH-04 的口径描述已改正，并加上 `inp < cr` 回退次数的统计。

## G1.5 裁定（AC2）
<!-- 协调者代人裁定：人于 2026-12-06 进入无人模式并要求修完提 PR。架构师 north 复核通过。人可在合并前推翻。 -->

| 编号 | 事项 | 裁定 |
|---|---|---|
| D1 | CH 主口径 | 最近一次**有效**请求：`cache_read / (input + cache_read + cache_creation)`；qoder 的 `input_tokens` 含缓存，分母直接用 `input_tokens`。有效请求的判定：cc 跳过 `isSidechain`、`<synthetic>`、`isApiErrorMessage`、`isUnmetered` 与 prompt 为 0 的条目；pi 跳过 prompt 为 0 或 `stopReason` 是 `aborted`、`error` 的条目；agy 跳过 `input + cache_read == 0`；qc 跳过 `input == 0`；oc 跳过 `input + cache_read + cache_creation == 0`。cc 与 agy 的原生 `current_usage` 只在 `native_prompt > 0` 时覆盖 transcript。 |
| D2 | `cache_read == 0` | 统一判定：`show_ch = (last_prompt > 0) and (session_cache_r + session_cache_w + last_cache_r + last_cache_w > 0)`。成立且 `last_cache_r == 0` 时显示 `CH0.00%`，否则隐藏。各宿主用现有变量：cc 用 `st["cache_r"] + st["cache_w"] + ch_cache + ch_cache_w`；qc 用 `st["cache_r"] + st["cache_w"]`；agy 用 `st["cache_r"] + ch_cache + ch_cache_w`；pi 用累计 `cacheRead + cacheWrite`；oc 用累计 `cacheRead + cacheWrite` 与末条的 `last*`。 |
| D3 | qc | 删除 `current_usage` 原生路径；删除 `inp >= cr` 启发式，不留任何退回分支，分母直接用 `input_tokens`，ctx% 的回退同式。 |
| D4 | oc | 改为最近一次有效请求。`OcInput` 保留累计字段，新增可选的 `lastInputTokens`、`lastCacheRead`、`lastCacheWrite`，由 `wren-oc.tsx` 反向扫描 `messages`，取最后一条 `in + cr + cw > 0` 的 assistant，外层保留 `try/catch`。`--live` 对 oc 打印 SKIP；README 与 PR 注明 oc 只经代码与夹具验证。 |
| D5 | 钳制 | 五宿主统一钳到 `[0, 100]`，两位小数，半偶舍入。 |
| D6 | cc 的 `↑in ↓out R` 去重 | 不在本目标做，转「wren 整体优化一轮」。 |
| D7 | 60 列左右 CH 被折叠 | 不在本目标做，转「wren 整体优化一轮」。 |
| D8 | agy 的 `transcript_path` 失配 | 并入本目标，见 AC9。 |

依据是同目录诊断文件。D3 与 D2 的最终形式采纳了架构师的复核意见。

### 修订 2：ctx%（2026-12-06）

| 编号 | 事项 | 裁定 |
|---|---|---|
| D9 | ctx% 的定义 | cc / qc / agy：最近一次有效请求的 prompt token 数 ÷ 窗口大小，两位小数（qc 与 agy 钳到 0 到 100，cc 维持现状）；压缩后到首请求前保留 `postTokens` 回退；同一行里与 CH 取同一次请求。pi / oc 保持各自宿主的口径（都含 output；pi 压缩后到下一次回复前显示 `?`）。 |
| D9a | agy | 窗口已知时 `current_usage` 三项之和 → transcript 末次有效请求；窗口未知或两者皆无时用宿主 `used_percentage`（保留两位小数，不猜窗口）。 |
| D9b | qc | `total_input_tokens` → `postTokens` → transcript 末次有效请求 → `used_percentage` 兜底。兜底值是 JSON 整数时显示 `NN%/窗口`，不补零；浮点仍两位小数。色档与窄档图标照常解析。 |
| D9c | payload 缺窗口 | 维持按模型名里的 `[1m]` 猜，文档写明这是猜的值。 |
| D9d | cc 的 `↑in ↓out R` 去重 | 留在目标二的 OP-02。 |
| D9e | `wren-cc.py` 与 `wren-qc.py` 的窗口判定没排除 bool | 留在目标二的 OP-04。 |

依据是同目录取证文件 `2026-12-06-wren-cache-hit-rate-ctx.md`。架构师 north 复核后全部同意，补了四点：pi 与 oc 豁免、压缩后保留 `postTokens`、只有 JSON 整数才不补零、T121 会因此变成死测试（由 CH-13 处理）。方案修订 2 的任务清单同轮通过 G1。

## 执行记录
<!-- 谁裁决谁追加一行 -->
| 时间 | 门 | 结论 | 原因 |
|---|---|---|---|
| 2026-12-06 | G0 | 通过 | 人确认需求说明；补充：cc / qc / pi / agy 四个宿主上数值明显不对，未给具体数值 |
| 2026-12-06 | 方案 | 完成 | 架构师 north 写入方案与验收标准（71 行，AC1–AC8，两阶段）；协调者转交 |
| 2026-12-06 | 拆解 | 完成 | 技术负责人 flint 拆成 10 张卡（CH-01 到 CH-05 只读取证，CH-06 到 CH-10 待 G1.5）；提交 G1 |
| 2026-12-06 | G1 | 退回（第 1 次） | 架构师 north：AC2 缺覆盖说明；对拍器排在 CH-08 造成依赖倒置；阶段二各卡缺完成条件；CH-04 把 qc 启发式写反 |
| 2026-12-06 | 修订 | 完成 | 清单改为对拍器先建（CH-06）、阶段二串行并逐卡写完成条件、改正 CH-04；重新提交 G1 |
| 2026-12-06 | G1 | 通过（第 2 次） | 架构师 north：复审五项全部满足。阶段一严格只读，未过 G1.5 不得派 CH-06 到 CH-10；CH-09 若同步根目录 `INSTALL.md` 的用例数，须在交付单明示属文档计数同步 |
| 2026-12-06 | CH-02 交付门 | 通过 | flint 核验：提交 bb64894 只含诊断文件，无残留。静态查到字段名，但定不了 `input_tokens` 含不含缓存 |
| 2026-12-06 | 真机抓取 | 完成 | 协调者用 `WREN_DEBUG_DUMP` 起探针 agy 抓到 23 份 payload（两次模型请求）：原生 `input_tokens` 不含缓存；但 `transcript_path` 指向不存在的 `~/.gemini/antigravity/`，真实文件在 `~/.gemini/antigravity-cli/`，wren-agy 在真机上一直走回退。探针加过一条 `trustedWorkspaces`，已还原。证据提交 2ec34e7 |
| 2026-12-06 | 方案增补 #1 | 完成 | 架构师 north 新增 AC9（agy transcript 路径重映射与脱敏夹具），并入 CH-06、CH-07、CH-09、CH-10；另给 G1.5 三项技术建议。协调者已合入状态文件 |
| 2026-12-06 | CH-03 交付门 | 通过 | flint 核验：提交 15dbbeb 只含诊断文件，无残留；独立复核数字逐项吻合（312 会话、6101 条、131 个会话末条为零 usage，其中 42 个本可显示 CH） |
| 2026-12-06 | 派活 | 完成 | CH-04 派给工作者 anvil |
| 2026-12-06 | CH-04 交付门 | 通过 | flint 核验：提交 76ad513 只含诊断文件，无残留；独立复核 665 条 qoder usage 全部 `inp >= cr` 且 `context_usage_ratio` 按含缓存成立；oc 的 CH 取自会话累计，代码位置属实 |
| 2026-12-06 | 派活 | 完成 | CH-05 派给工作者 anvil |
| 2026-12-06 | CH-05 交付门 | 通过 | flint 核验：提交 92bbde4 只含诊断文件，无残留；部署副本与仓库一致；分支上无代码与测试改动。对照表 12 行里 10 行显示值等于末次有效真值，A 到 D 均有结论。AC1 产物齐备 |
| 2026-12-06 | G1.5 | 通过 | 协调者代人裁定 D1 到 D8，架构师 north 复核：增补后的任务清单 G1 通过；D3 采纳异议，不留退回分支；D2 采纳统一单行条件并勘误依据。放行阶段二 |
| 2026-12-06 | CH-06 交付门 | 通过 | flint 核验：提交 729b18e 只含对拍器与夹具；在隔离 worktree 重跑，离线 24 例 15 失败、本机 15 例 4 失败，与交付单一致；PII 断言经突变检查有效；参考实现与 G1.5 裁定逐条一致；本机模式只读 |
| 2026-12-06 | 派活 | 完成 | CH-07 派给工作者 anvil |
| 2026-12-06 | CH-07 交付门 | 通过 | flint 核验：提交 04995f7 只含五个 payload 与对拍器的 6 行 harness 修正；隔离 worktree 重跑，离线 24 例只剩 3 个旧缓存例失败、重映射场景通过、本机 15 例 0 失败；回归对拍 20 个不变场景逐字节相同、10 个缺陷场景按裁定改变；真实条件（不带 AGY_CONFIG_DIR）下坏路径重映射成功；路径穿越、FIFO 被拒绝；Python 3.8 语法与 3.9.6 实跑通过；启动耗时 +1.1ms |
| 2026-12-06 | 裁定 | 通过 | 工作者修改了对拍器的两处 harness 缺陷（用例间缓存污染、live 的 uuid 提取多一层目录），已如实报备。协调者逐行核对：参考实现、夹具、断言未动，两处修正本身正确，予以接受。flint 在 CH-06 交付门未能发现这两处，原因是「未修代码应为红」掩盖了它们 |
| 2026-12-06 | 派活 | 完成 | CH-08 派给工作者 anvil |
| 2026-12-06 | CH-08 交付门 | 通过 | flint 核验：提交 7f246d5 每个 payload 只加 5 行；隔离 worktree 重跑，离线 24 例 0 失败、本机 15 例 0 失败、重映射场景通过；收敛测试通过（37MB transcript、被污染的旧缓存、50ms 预算，9 次运行断点单调推进到文件尾并得到正确值）；回归对拍无新增差异；Python 3.8 语法通过 |
| 2026-12-06 | 派活 | 完成 | CH-09 派给工作者 anvil（等待超时一次，读屏确认仍在工作后续等） |
| 2026-12-06 | CH-09 交付门 | 退回（第 1 次） | 提交 ae4fa30：隔离重跑 197 / 196 / 0 / 1。flint 用真实套件做突变测试：T191、T196 变红；T52 在「对象形态 cache_creation 不求和」下仍绿，是死测试；T80 的 qc 一侧只断言丢序、未钉档位 |
| 2026-12-06 | CH-09 交付门 | 通过（第 1 次退回的处理） | 提交 3d2c81c：T52 改用显示规则并带对照，T80 的 qc 六档签名钉成常量。flint 独立突变复核：未突变显示 CH0.00%，关掉对象形态求和后 CH 隐藏 |
| 2026-12-06 | CH-09 交付门 | 退回（第 2 次） | flint 的突变测试：三个 payload 分别删掉 schema_ver 比较，对拍器的 cc、qc、agy 旧缓存场景全部仍通过，T197 也不变红。旧缓存夹具字段不全，都是被「字段不全」拒绝的，版本号比较本身没有任何用例守住 |
| 2026-12-06 | 派活 | 完成 | 第 2 次退回卡派给工作者 anvil；交付提交 dd367a9 |
| 2026-12-06 | CH-09 交付门 | 通过（第 2 次退回的处理） | 提交 dd367a9：隔离 worktree 重跑 197 / 196 / 0 / 1，对拍器离线 30 例 0 失败。flint 独立突变复核：三个 payload 分别删掉 schema_ver 比较，对应的 ver-mismatch 场景全部变红、退出 1。附一项欠账：旧缓存夹具改成字段齐全后，「状态字段齐全」这一闸不再有用例守着（删掉 all(k in old …) 三个 payload 都全绿），并入下一张动对拍器的卡 |
| 2026-12-06 | 派活 | 完成 | CH-10 派给工作者 anvil；交付提交 5b9fb8c |
| 2026-12-06 | CH-10 交付门 | 通过 | 提交 5b9fb8c 只改 zoo-scripts/wren/README.md（+37/−10）。flint 逐句对代码：五宿主公式、有效请求的跳过条件、显示规则与钳制、半偶舍入（pi 与 oc 的 quantize2，cc 的 %.2f）、agy 的 transcript_path 回退顺序都与实现一致。顶层 README 与四张 SVG 只出现图标名与示例数值，不用同步。north 的复核并入终审 |
| 2026-12-06 | 需求变更 | 取证完成 | 人反馈「除了缓存命中率，上下文窗口的占用大小也不精确」。取证写在 docs/superpowers/plans/2026-12-06-wren-cache-hit-rate-ctx.md：qc 的 used_percentage 是整数，却被格式化成两位小数（真实会话 3.00% 对精确值 2.62%）；agy 的原生百分比基于宿主自估量，与同一行的 CH 不同源（2.02% 对 1.41%）；cc、pi、oc 取精确值 |
| 2026-12-06 | G1.5（修订 2）与 G1 | 通过 | 协调者代人裁定 D9 到 D9e，写入「G1.5 裁定（修订 2）」与 AC10；任务清单追加 CH-11 到 CH-14。架构师 north 复核：全部同意，清单覆盖完整、依赖无倒置，提示 T121 会变成死测试、T109 与 T124 与 T125 的夹具要改。人可在合并前推翻 |
| 2026-12-06 | 派活 | 完成 | CH-11 派给工作者 anvil；交付提交 2abb462 |
| 2026-12-06 | CH-11 交付门 | 退回（第 1 次） | 提交 2abb462 在隔离 worktree 复跑：47 例恰好两行红，三个 missing-field 守卫通过。但 ctx-agy-no-win 是假通过：run_case 给所有场景先放了默认窗口 1000000，这个场景实际渲染 22.00%/1M，文本检查又是子串包含，所以照样通过；真正不带窗口的 payload 渲染 22.00%，这条规则无人守。另有三处要改：ctx-qc-pct-int 的文本钉是软的，应改硬（未修代码上应恰好三行红）；参考实现的不补零条件、cc 的兜底、qc 缺窗口的猜法与裁定不一致；--live 的 ctx 参考值漏了压缩后尚无新请求的状态 |
| 2026-12-06 | 派活 | 完成 | 第 1 次退回卡派给工作者 anvil；交付提交 2d05c6b |
| 2026-12-06 | CH-11 交付门 | 通过（第 1 次退回的处理） | 提交 2d05c6b 只改对拍器。隔离 worktree 复跑：47 例恰好三行红（ctx-qc-exact、ctx-qc-pct-int、ctx-agy-usage），missing-field 三行通过，--live 24 例 0 失败。flint 独立突变：把默认窗口加回 ctx-agy-no-win，该行变红；三个 payload 分别删掉 all(k in old …)，对应的 missing-field 各自变红。CH-09 留下的字段齐全守卫欠账至此结清 |
| 2026-12-06 | 派活 | 完成 | CH-12 派给工作者 anvil |
| 2026-12-06 | CH-12 交付门 | 通过 | 提交 f98436c 只改 wren-qc.py 与 wren-agy.py。隔离 worktree 复跑：对拍器离线 47 例 0 失败（三个红场景转绿），本机 24 例 0 失败；回归对拍 29 项不变、仅保留 CH-07 既定的 oc 一项差异。flint 独立突变：qc 改回原生优先，ctx-qc-exact 显示 3.00 对 2.62 变红；qc 整数兜底补零，ctx-qc-pct-int 变红；agy 改回原生优先，ctx-agy-usage 显示 2.02 对 1.41 变红。真实数据：qc 会话显示 2.62%/1M（原 3.00%），agy 真机抓取显示 1.41%/1.0M（原 2.02%），与同一行的 CH 同源。套件此时 197 / 193 / 3 / 1，红的 T49、T109、T125 都钉着旧优先级，留给 CH-13 |
| 2026-12-06 | 记录 | 转目标二 | qc 的整数兜底分支没有钳到 100，以及 T188（agy 慢 git）在高负载下红过一次、单独复跑通过：两条都转目标二的 OP-04 与 OP-08 |
| 2026-12-06 | 派活 | 完成 | CH-13 派给工作者 anvil |
| 2026-12-06 | CH-13 交付门 | 通过 | 提交 c102553 改了 7 个文件（测试脚本、用例书、INSTALL、testing.md、两张 SVG、README 的 T 范围），用例总数 197→201。隔离 worktree 复跑：套件 201/200/0/1，对拍器离线 47 例 0 失败、本机 24 例 0 失败。flint 独立突变复核：qc 改回原生优先 → T198 显示 3%/1M 而非 2.62%；qc 整数兜底补零 → T199 显示 23.00%/1M；qc 去掉 used_percentage 净化 → T121 纯兜底 NaN 显示 0.00%；agy 改回原生优先 → T200 显示 2.02%/1.0M；cc 删掉 all(k in old …) → T201 显示 CH10.00%。五行 FAIL 全部确认，还原后干净 |
| 2026-12-06 | 派活 | 完成 | CH-14 派给工作者 anvil |
| 2026-12-06 | CH-14 交付门 | 通过 | anvil 的模型限额 429（18:29 重置），CH-14 由协调者 flint 直接完成，提交 983a42f 只改 zoo-scripts/wren/README.md。逐句对代码：cc 的缺窗口猜法、qc 的四级顺序与整数不补零、agy 的 current_usage 优先与无窗口不猜、pi 与 oc 的宿主口径，全部与实现一致 |
| 2026-12-06 | 终验收 | 第 1 轮 | 提交 3502cd8：AC6 的 INSTALL.md 不在预期目录列表（已修）；--live 有 2 个 FAIL（活跃会话竞态，已修：跳过 60 秒内有写入的会话）；T188 在高负载下红（转目标二 OP-08）；parity 的 oc 一项差异是 CH-07 既定的 |
| 2026-12-06 | G3 终审 | 有条件通过 | 架构师 north：代码、测试、README 逐项核对均符合 D1–D9e 与 AC1–AC10。放行条件：终验收全绿 + PR 描述明示代裁、oc 缺真机、合并后须 wren install。建议顺手修 README 的未闭合粗体（已修）。残余边界转目标二 OP-04 |
| 2026-12-06 | 终验收 | 第 2 轮 | 提交 4478f5c：套件 201/200/0/1，对拍器离线 47 例 0 失败、本机 24 例 0 失败，parity 只剩 CH-07 既定的 oc 一项差异。AC6 的目录列表在脚本里还是旧的，已修脚本后重跑第 3 轮 |
| 2026-12-06 | 终验收 | 第 3 轮通过 | 提交 4478f5c：AC6 22 个文件全部在预期目录；Python 3.8 语法通过；对拍器离线 47 例 0 失败、本机 24 例 0 失败；回归对拍只剩 CH-07 既定的 oc 一项差异；套件 201/200/0/1；真实数据渲染 qc 2.62%/1M、agy 1.41%/1.0M。north 终审的放行条件已满足 |
| 2026-12-06 | 提 PR | 完成 | PR #14 https://github.com/Spoon94/cli-zoo/pull/14，39 个提交，22 个文件。目标一完成，开始目标二（优化一轮）
| 2026-12-06 | 派活 | 完成 | CH-01 派给工作者 anvil，hao 任务 `cc9a30c7b679`；交付提交 d8d9604 |
| 2026-12-06 | CH-01 交付门 | 通过 | flint 核验：分支头等于交付单 SHA，提交只含诊断文件，无残留；抽查三项结论与诊断一致（末条 synthetic 零 usage 的会话现为 3 个，anvil 当时数到 4 个） |
