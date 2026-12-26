[中文](./README.zh-CN.md) | [English](./README.md)

# cli-zoo

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](./LICENSE)
[![GitHub Stars](https://img.shields.io/github/stars/Spoon94/cli-zoo?style=social)](https://github.com/Spoon94/cli-zoo)
[![Shell: Bash](https://img.shields.io/badge/Shell-Bash-1f425f.svg)](#)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](#contributing)

> A personal collection of small command-line tools, organized in a separate directory per tool and ready to use out of the box.

Each tool lives under [`zoo-scripts/<animal name>`](./zoo-scripts) (either a single script or a multi-file directory; the entry point is directly executable). Symlink it into `$PREFIX` (`/usr/local/bin` by default) with `cli-zoo-install.sh` in the repository root to use it globally.

## Table of Contents

- [Quick start](#quick-start)
- [Tool list](#tool-list)
  - [otter](#otter)
  - [wren](#wren)
- [Install and uninstall](#install-and-uninstall)
- [Contributing](#contributing)
- [License](#license)

## Quick start

Taking `otter` as an example:

```bash
# 1. Clone this repository
git clone https://github.com/Spoon94/cli-zoo.git
cd cli-zoo

# 2. Install otter into /usr/local/bin (sudo may be required)
./cli-zoo-install.sh otter

# 3. Verify
otter -h
```

If you would rather not touch `/usr/local/bin`, use `PREFIX` to specify any writable directory:

```bash
PREFIX=$HOME/bin ./cli-zoo-install.sh otter
```

## Tool list

### [otter](./zoo-scripts/otter)

Uses tmux to combine an AI CLI tool, a file manager, an editor and a git client into a ready-to-use development session layout, so one command gets you into a working state.

```bash
otter -c <tool> [-s <session>]   # Start or reuse a session
otter -ks <session>              # Kill the specified session
otter -h                         # Help
```

Allowed values for `-c` (the `ALLOWED_TOOLS` allowlist): `claude`, `qodercli`, `opencode`. The layout is the CLI tool on the left, yazi in the upper right and an empty shell in the lower right; when `nvim` / `lazygit` is detected, one window is opened for each; missing soft dependencies degrade automatically.

### [wren](./zoo-scripts/wren)

wren installs a two-line statusline (Dracula color scheme) into 6 hosts: Claude Code (`cc`), pi (`pi`), Qoder CLI (`qc`), opencode (`oc`), Antigravity CLI (`agy`), Codex CLI (`codex`).
The names in parentheses are the target names for `wren install`.
wren copies the files to each host. After installation, the hosts no longer depend on the location of this repository.

![wren overview](./docs/wren-card.svg)

![Preview of the wren statusline (top: wide tier; bottom: narrow tier)](./docs/wren-preview.svg)

When the terminal is 66 columns wide or more, wren renders the wide tier. When it is 65 columns wide or less, cc, pi, agy and codex render the narrow tier.
The narrow tier uses 3 kinds of icons: `◈` cache hit rate, `▂▄▆█` context usage quartile, `⏱` time to first chunk.
The narrow tier covers 4 hosts. qc needs `WREN_QC_NARROW=1` because the host gives no terminal width; oc does not implement it yet. codex gets the pane width from herdr (its footer width) and stays wide when herdr is unavailable.

The codex side uses Codex CLI's experimental `tui_extensions_statusline` feature together with a long-lived MCP statusline provider (`wren-codex.py`).
The installer forwards `HERDR_SOCKET_PATH`, `HERDR_BIN_PATH`, `HERDR_SESSION` and `XDG_CONFIG_HOME` to the provider through `[mcp_servers.wren-statusline] env_vars` (forwarding `HERDR_SESSION` and `XDG_CONFIG_HOME` prevents a named session or custom XDG directory from being mis-probed as the default herdr instance); when herdr is running, the provider resolves its `workspace:tab:pane` coordinates and pane width from herdr. When the daemon environment has no `HERDR_SOCKET_PATH` and no `HERDR_SESSION`, it falls back to the herdr default socket: only when `XDG_CONFIG_HOME` is non-empty and absolute does it check `$XDG_CONFIG_HOME/herdr/herdr.sock`; only when `XDG_CONFIG_HOME` is empty and `HOME` is absolute does it check `$HOME/.config/herdr/herdr.sock` (a non-empty relative XDG or missing socket never falls back to HOME); a non-empty missing/directory `HERDR_SOCKET_PATH` fails without fallback, and `env_vars` still forwards custom paths.
For exact pane identity without wrapping `codex`, install the Herdr Codex integration (`herdr integration install codex`, check with `herdr integration status`): its SessionStart hook reports `agent_session.value = thread_id`, which the provider matches first (Tier 1). Without the plugin (or with old Herdr / no session value) it falls back to the cwd/title heuristic, and a candidate bound to a different thread id is rejected.
After `wren install codex`, restart the Codex TUI, enable Custom status line in `/experimental`, and select the `wren-statusline` provider in `/statusline`.

```bash
./cli-zoo-install.sh wren                  # Step 1: install wren into $PREFIX
wren install [cc|pi|qc|oc|agy|codex|all]   # Install to the hosts. Default: all. Idempotent. Aliases: claude, qoder, opencode, antigravity
wren uninstall [cc|pi|qc|oc|agy|codex|all] # Uninstall. Default: all
wren -h                                    # Show help
```

Installing to cc / qc / agy / oc / codex requires python3; installing pi alone does not. `all` does not check whether a host is installed:
if Antigravity CLI or Codex CLI is not installed and you do not want it to generate `~/.gemini/antigravity-cli/settings.json` or write `~/.codex/config.toml` out of nowhere, install per target instead (`cc`, `pi`, `qc`, `agy`, `oc`, `codex` can each be installed on their own).

For the differences between the six hosts, installer details and the full arguments, see [zoo-scripts/wren/README.md](./zoo-scripts/wren/README.md); for tests (214 cases, authoritative count in `.test_task/wren-test.md`), see [docs/testing.md](./docs/testing.md).

## Install and uninstall

```bash
./cli-zoo-install.sh <tool>     # <tool> options: otter, wren
./cli-zoo-uninstall.sh <tool>   # Idempotent: exits 0 successfully when the target does not exist
```

| Environment variable | Default | Description |
|----------|--------|------|
| `PREFIX` | `/usr/local/bin` | Target directory of the symlink. Created automatically with `mkdir -p` if it does not exist. |

At install time the installer checks that the source script exists and is executable (`chmod +x` if necessary); if a file or symlink already exists at the target, it is removed first with `rm -f`, then `ln -s <repo>/zoo-scripts/<tool> $PREFIX/<tool>` (wren is a multi-file tool, so the symlink points at the entry script inside the directory, `zoo-scripts/wren/wren`). If the write fails (insufficient permission), you are prompted to retry with `sudo PREFIX=$PREFIX ./cli-zoo-install.sh <tool>`.

> **wren's two-stage installation is deliberate**: the `$PREFIX/wren` installed by `cli-zoo-install.sh` is a **symlink** (it follows the repository, so changes to the script take effect immediately);
> what `wren install` puts on the hosts are **file copies** (the statusline keeps working after the repository is moved or deleted; updating requires rerunning `wren install`).

| target | Host | Payload copy | Config written |
|--------|------|--------------|------------|
| `cc` | Claude Code | `<same directory as settings.json>/wren-cc` | `statusLine` in `settings.json` |
| `pi` | pi | `$PI_EXT_DIR/wren-pi.ts` | None (pi loads it automatically) |
| `qc` | Qoder CLI | `$QODER_CONFIG_DIR/wren-qc.py` | `statusLine` in `settings.json` |
| `agy` | Antigravity CLI | `$AGY_CONFIG_DIR/wren-agy.py` | `statusLine` in `settings.json` |
| `oc` | opencode | `<same directory as tui.json>/plugins/wren-oc.tsx` (together with `wren-oc.ts`) | The `plugin` array in `tui.json` |
| `codex` | Codex CLI | `$CODEX_HOME/wren-codex.py` | `[features]`, `[mcp_servers.wren-statusline]` and `[tui]` in `config.toml` |

The payloads land by default in `~/.claude`, `~/.pi/agent/extensions`, `~/.qoder`, `~/.gemini/antigravity-cli`, `~/.config/opencode`, `~/.codex`.
The write touches only `statusLine` / `plugin` / the three codex keys in `config.toml`; all other keys and their order are preserved as they are.

**When uninstalling wren, remove the wiring first and then wren itself**, otherwise the payload copies and config wiring in the two right-hand columns of the table above are left behind:

```bash
wren uninstall              # Remove the wiring from the six hosts
./cli-zoo-uninstall.sh wren # Then remove wren itself
```

## Contributing

PRs and issues are welcome:

- Adding a tool: put the script in `zoo-scripts/`, append a section to "Tool list" in this README, and fill in the matching `case` branches of `cli-zoo-install.sh` / `cli-zoo-uninstall.sh` along with the test cases (see [docs/testing.md](./docs/testing.md)).
- Fixing/improving an existing tool: it is recommended to discuss in an Issue first and then open a PR.
- Commit convention: following [Conventional Commits](https://www.conventionalcommits.org/) is recommended.

## License

[MIT](./LICENSE)
