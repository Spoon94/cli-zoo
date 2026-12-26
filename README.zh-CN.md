[中文](./README.zh-CN.md) | [English](./README.md)

# cli-zoo

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)
[![GitHub Stars](https://img.shields.io/github/stars/Spoon94/cli-zoo?style=social)](https://github.com/Spoon94/cli-zoo)
[![Shell: Bash](https://img.shields.io/badge/Shell-Bash-1f425f.svg)](#)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](#贡献)

> 个人收藏并整理的命令行小工具集合，按工具拆分目录组织，开箱即用。

每个工具存放在 [`zoo-scripts/<动物名>`](./zoo-scripts) 下（单脚本或多文件目录均可，入口可直接执行），通过仓库根目录的 `cli-zoo-install.sh` 软链到 `$PREFIX`（默认 `/usr/local/bin`）即可全局使用。

## 目录

- [快速开始](#快速开始)
- [工具列表](#工具列表)
  - [otter](#otter)
  - [wren](#wren)
- [安装与卸载](#安装与卸载)
- [贡献](#贡献)
- [License](#license)

## 快速开始

以安装 `otter` 为例：

```bash
# 1. 克隆本仓库
git clone https://github.com/Spoon94/cli-zoo.git
cd cli-zoo

# 2. 安装 otter 到 /usr/local/bin（可能需要 sudo）
./cli-zoo-install.sh otter

# 3. 验证
otter -h
```

不想动 `/usr/local/bin` 时，可用 `PREFIX` 指定任意可写目录：

```bash
PREFIX=$HOME/bin ./cli-zoo-install.sh otter
```

## 工具列表

### [otter](./zoo-scripts/otter)

用 tmux 把 AI CLI 工具、文件管理器、编辑器、git 客户端组合成一套开箱即用的开发会话布局，一条命令进入工作状态。

```bash
otter -c <tool> [-s <session>]   # 启动或复用一个 session
otter -ks <session>              # 杀掉指定 session
otter -h                         # 帮助
```

`-c` 可选值（白名单 `ALLOWED_TOOLS`）：`claude`、`qodercli`、`opencode`。布局为左 CLI 工具 + 右上 yazi + 右下空 shell，检测到 `nvim` / `lazygit` 时各开一个 window；软依赖缺失自动降级。

### [wren](./zoo-scripts/wren)

wren 把两行 statusline（Dracula 配色）装到 6 个宿主：Claude Code（`cc`）、pi（`pi`）、Qoder CLI（`qc`）、opencode（`oc`）、Antigravity CLI（`agy`）、Codex CLI（`codex`）。
括号里是 `wren install` 的 target 名。
wren 复制文件副本到宿主。安装完成后，宿主不再依赖本仓库的位置。

![wren 概览](./docs/wren-card.zh-CN.svg)

![wren statusline 预览（上：宽档；下：窄档）](./docs/wren-preview.zh-CN.svg)

终端宽 ≥ 66 列时，wren 渲染宽档。终端宽 ≤ 65 列时，cc、pi、agy 与 codex 渲染窄档。
窄档用 3 类图标：`◈` 缓存命中率、`▂▄▆█` 上下文占用四分位、`⏱` 首片延迟。
窄档覆盖 4 个宿主。qc 拿不到终端宽，需设 `WREN_QC_NARROW=1`；oc 暂不实现。codex 从 herdr 取得窗格宽度（即宿主 footer 宽度），没有 herdr 时走宽档。

codex 侧走 Codex CLI 的实验特性 `tui_extensions_statusline` 加长驻 MCP statusline provider（`wren-codex.py`）。
安装器通过 `[mcp_servers.wren-statusline] env_vars` 把 `HERDR_SOCKET_PATH`、`HERDR_BIN_PATH`、`HERDR_SESSION` 与 `XDG_CONFIG_HOME` 转发给 provider（转发后两者可避免命名会话或自定义 XDG 目录被误探测成默认 herdr 实例）；herdr 运行时，provider 从 herdr 解析 `workspace:tab:pane` 坐标与窗格宽度。daemon 环境没有 `HERDR_SOCKET_PATH` 且没有 `HERDR_SESSION` 时回退 herdr 默认 socket：仅当 `XDG_CONFIG_HOME` 非空且为绝对路径才查 `$XDG_CONFIG_HOME/herdr/herdr.sock`；仅当 `XDG_CONFIG_HOME` 为空且 `HOME` 为绝对路径才查 `$HOME/.config/herdr/herdr.sock`（XDG 非空但相对/无 socket 时不回落 HOME）；非空的 `HERDR_SOCKET_PATH` 缺失/为目录时直接失败不回退，`env_vars` 仍转发自定义路径。
不接管 Codex 启动入口的精确 pane 身份：推荐先执行 `herdr integration install codex`（用 `herdr integration status` 诊断）。其 SessionStart hook 上报 `agent_session.value = thread_id`，provider 优先按它精确匹配（Tier 1）；没有 plugin、旧版 Herdr 或会话值为空时回退 cwd/标题启发式，且绑定到其它 thread id 的候选会被拒绝。
执行 `wren install codex` 后需要重启 Codex TUI，在 `/experimental` 开启 Custom status line，再在 `/statusline` 选择 `wren-statusline` provider。

```bash
./cli-zoo-install.sh wren                  # 第一步：把 wren 装到 $PREFIX
wren install [cc|pi|qc|oc|agy|codex|all]   # 装到宿主。默认 all。幂等。别名：claude、qoder、opencode、antigravity
wren uninstall [cc|pi|qc|oc|agy|codex|all] # 卸载。默认 all
wren -h                                    # 显示帮助
```

装到 cc / qc / agy / oc / codex 需要 python3，只装 pi 不需要。`all` 不检查宿主装没装：
没装 Antigravity CLI 或 Codex CLI、又不想让它凭空生成 `~/.gemini/antigravity-cli/settings.json` 或写入 `~/.codex/config.toml`，就按 target 分开装（`cc`、`pi`、`qc`、`agy`、`oc`、`codex` 均可单独装）。

六个宿主的差异、安装器细节、完整参数，见 [zoo-scripts/wren/README.md](./zoo-scripts/wren/README.md)；测试（214 条用例，总数以 `.test_task/wren-test.md` 为准）见 [docs/testing.md](./docs/testing.md)。

## 安装与卸载

```bash
./cli-zoo-install.sh <tool>     # <tool> 可选值：otter、wren
./cli-zoo-uninstall.sh <tool>   # 幂等：目标不存在时直接成功 exit 0
```

| 环境变量 | 默认值 | 说明 |
|----------|--------|------|
| `PREFIX` | `/usr/local/bin` | 软链目标目录。目录不存在时会自动 `mkdir -p`。 |

安装时检查源脚本存在且可执行（必要时 `chmod +x`），目标位置已有文件或软链则先 `rm -f`，再 `ln -s <repo>/zoo-scripts/<tool> $PREFIX/<tool>`（wren 因是多文件工具，软链的是目录内的入口脚本 `zoo-scripts/wren/wren`）。写入失败（权限不足）时会提示用 `sudo PREFIX=$PREFIX ./cli-zoo-install.sh <tool>` 重试。

> **wren 的两级安装是刻意的**：`cli-zoo-install.sh` 装的 `$PREFIX/wren` 是**软链**（跟随仓库，改脚本即时生效）；
> `wren install` 装到宿主的是**文件副本**（仓库被移走/删除后 statusline 照常工作，更新需重跑 `wren install`）。

| target | 宿主 | payload 副本 | 写入的配置 |
|--------|------|--------------|------------|
| `cc` | Claude Code | `<settings.json 同目录>/wren-cc` | `settings.json` 的 `statusLine` |
| `pi` | pi | `$PI_EXT_DIR/wren-pi.ts` | 无（pi 自动加载） |
| `qc` | Qoder CLI | `$QODER_CONFIG_DIR/wren-qc.py` | `settings.json` 的 `statusLine` |
| `agy` | Antigravity CLI | `$AGY_CONFIG_DIR/wren-agy.py` | `settings.json` 的 `statusLine` |
| `oc` | opencode | `<tui.json 同目录>/plugins/wren-oc.tsx`（连同 `wren-oc.ts`） | `tui.json` 的 `plugin` 数组 |
| `codex` | Codex CLI | `$CODEX_HOME/wren-codex.py` | `config.toml` 的 `[features]`、`[mcp_servers.wren-statusline]` 与 `[tui]` |

payload 默认落在 `~/.claude`、`~/.pi/agent/extensions`、`~/.qoder`、`~/.gemini/antigravity-cli`、`~/.config/opencode`、`~/.codex`。
写入只动 `statusLine` / `plugin` / `config.toml` 里的三项 codex 键，其余键与顺序原样保留。

**wren 卸载要先拆线再卸本体**，否则上表右两列的 payload 副本和配置接线会留下：

```bash
wren uninstall              # 拆掉六个宿主的接线
./cli-zoo-uninstall.sh wren # 再摘掉 wren 本体
```

## 贡献

欢迎 PR 和 Issue：

- 新增工具：把脚本放到 `zoo-scripts/`，在本 README「工具列表」中追加一节，并配套补齐 `cli-zoo-install.sh` / `cli-zoo-uninstall.sh` 的 `case` 分支与测试用例（见 [docs/testing.md](./docs/testing.md)）。
- 修复/改进现有工具：建议先在 Issue 中讨论后再提 PR。
- 提交规范：建议遵循 [Conventional Commits](https://www.conventionalcommits.org/)。

## License

[MIT](./LICENSE)
