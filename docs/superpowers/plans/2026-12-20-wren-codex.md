# wren 适配 Codex CLI（2026-12-20）

## 需求说明
<!-- 协调者写。人于 2026-12-20 下达：「团队作战，各司其职，完成wren codex适配，最终用新的分支提交PR，禁止测试过程的孤儿进程，内存泄露」，未另行走人工确认。 -->
- 目标：给 wren 增加第六个宿主 Codex CLI（`codex`），与现有五宿主同构的两行状态栏（行1 目录与 git 与 herdr 位置与宿主徽标，行2 指标），可安装、可卸载、有测试守门、文档同步。
- 范围内：新增 `zoo-scripts/wren/wren-codex.py`（按 Codex 的扩展点实现，具体形态以方案为准）；安装器 `zoo-scripts/wren/wren` 增加 `codex` 目标并参与 `all`；测试（套件、对拍器 `wren-ch-verify.py` 接入第六宿主、性能与资源基准）；文档（README、INSTALL、`zoo-scripts/wren/README.md`、`AGENTS.md`、`docs/testing.md`）与四张 SVG 由 5 宿主更新为 6 宿主。
- 范围外：不改现有五个宿主（cc/qc/pi/oc/agy）的行为与口径；不做实验特性以外的 hack；不在自动化里启动真实的 Codex 会话（真实 TUI 验收属于 G3，由人做）。
- 约束：
  - 两行输出契约不变；payload 保持 Python 3.8 语法；安装器保持 macOS 系统 bash 3.2 可用；CH 与 ctx% 沿用已裁定的口径（CH 取最近一次有效请求；ctx% 取最近一次有效请求的 prompt ÷ 窗口，无窗口不猜 200K，钳 [0,100]）。
  - 性能与资源：常驻进程不得导致 CPU 猛增、不得特别吃内存（RSS 有界）、不得留僵尸进程或孤儿进程；**测试过程中禁止留孤儿进程，也禁止内存泄露**——每个用例与基准跑完都要检查没有残留进程、内存不随轮询增长。
  - 测试不得触碰用户真实的 `~/.codex` 配置：一切安装/卸载/读取测试都重定向到临时 `CODEX_HOME`。
  - README 文字改动要同步 `docs/` 下四张 SVG；文档中英互译保持一致。
  - 无人模式（人已下令）：口径与取舍由协调者代裁，架构师复核，人可在合并前推翻。
  - 新分支 `feat/wren-codex-host`，worktree `/Users/spoon/Code/.worktrees/wren-codex`；PR 用 `gh pr create --base main`，**不合并 PR，不 push 到 main**；`gh` 失败如实报告，不绕过。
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
```

## 方案与验收标准
<!-- 架构师写：待 lumen v2 与 north G1 通过后并入 -->

## 任务清单
<!-- 技术负责人写：待 G1 通过后填 -->

## 执行记录
<!-- 谁裁决谁追加一行 -->
| 时间 | 门 | 结论 | 原因 |
|---|---|---|---|
| 2026-12-20 | 需求 | 已定 | 人下令无人模式：团队作战完成 wren codex 适配，新分支提交 PR，禁止测试过程留孤儿进程与内存泄露。建立分支 feat/wren-codex-host 与 worktree |
| 2026-12-20 | 方案 v1 | 已审，需修订 | lumen 调研给出 v1（MCP statusline provider 路径）；north 审核：选型接受，但口径（ctx%、时长、CH）、长驻资源与生命周期、TOML 写入方式、宽度与协议上限存在硬缺口，需修订并先做 C0 只读取证 |
| 2026-12-20 | 派活 | 进行中 | 把 north 审核意见交给 lumen 修订出 v2 |
