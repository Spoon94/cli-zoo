# AGENTS.md

Guidance for coding agents working in **cli-zoo**. Humans should read `README.md` / `README.zh-CN.md`
and `INSTALL.md` / `INSTALL.zh-CN.md`.

## What this repository is

cli-zoo is a small collection of CLI tools for terminal/agent workflows. Each tool lives under
`zoo-scripts/` as either a single script (`otter`) or a directory (`wren/`); the entry point is what
`cli-zoo-install.sh` symlinks into `$PREFIX`.
The two current tools are **otter** (tmux layout) and **wren** (two-line statusline for six agent hosts).

## Layout

| Path | Contents |
|------|----------|
| `zoo-scripts/<animal>` | One tool per name. `otter` is a single bash script; `wren` is a directory (the `wren` installer + payloads `wren-cc.py`, `wren-pi.ts`, `wren-qc.py`, `wren-oc.tsx`/`wren-oc.ts`, `wren-agy.py`, `wren-codex.py` + its `README.md`). |
| `cli-zoo-install.sh` / `cli-zoo-uninstall.sh` | Install/uninstall the `$PREFIX` symlinks. They do not wire host configs; wren does that itself via `wren install`. |
| `.test_scripts/` | Shell test suites (`otter-test.sh`, `wren-test.sh`), the Codex provider suite (`wren-codex-test.py`), the independent CH/ctx verifier (`wren-ch-verify.py`) and its fixtures (`wren-ch-fixtures/`). |
| `.test_task/` | Human-readable case catalog for each suite (`wren-test.md`); add a row for every new case. |
| `docs/` | `testing.md` (test overview) and the four SVGs used by the READMEs (`wren-card*.svg`, `wren-preview*.svg`). `docs/superpowers/plans/` holds working plans, not user docs. |
| Root `README*.md`, `INSTALL*.md` | English is the default; the `.zh-CN` files are translations and must stay in sync. |

## wren architecture and data rules

- **Six hosts**: Claude Code (`cc`), pi (`pi`), Qoder CLI (`qc`), opencode (`oc`), Antigravity CLI (`agy`), Codex CLI (`codex`).
  cc/qc/agy are statusline commands (stdin JSON → stdout text); pi is an in-process TS extension;
  oc is an in-process TUI plugin; codex is a long-lived stdio MCP statusline provider using experimental `tui_extensions_statusline`, and resolves its pane coordinates and width through herdr when available (Tier 1 exact `agent_session.value == thread_id` from the Herdr Codex integration, Tier 2 cwd/title heuristic).
- **Output contract**: exactly two lines, `rc=0`, empty stderr, on every path (including broken pipes
  and malformed payloads). Any fallback must still print two lines.
- **CH (cache hit rate)**: the most recent *valid* request, not the session cumulative.
  `cache_read / (input + cache_read + cache_creation)` for cc/agy/pi/oc; qc divides by
  `input_tokens` alone because qoder's input already includes cache; codex uses
  `cached_input_tokens / input_tokens` because its input is gross and includes cached/write tokens.
  Codex uses the D2 cache-activity gate and takes the latest valid token record. Display rules: hide if the
  session never had cache activity; show `CH0.00%` when the selected request has zero cache reads;
  otherwise two decimals, clamped to `[0, 100]`.
- **ctx%**: recent valid request prompt ÷ window, taking exact values first
  (`current_usage` / `total_input_tokens`), then compaction `postTokens`, then the transcript's last
  valid request, then `used_percentage` only where the host documents it. cc/qc/agy clamp to
  `[0, 100]` (ruling D10); codex uses last `input_tokens / window`, then `postTokens`,
  snapshot `used_tokens / window`, then `used_percentage`, hides when the window is missing, and
  does not guess 200K; qc's integer `used_percentage` is not zero-padded (`23%/1M`).
- **Tiers**: terminal width ≥66 renders wide; ≤65 renders narrow for cc/pi/agy/codex
  (qc needs `WREN_QC_NARROW=1`, oc has no narrow tier). codex gets its width from `herdr pane layout` (line budget width−2; stays wide without herdr). Narrow keeps CH/TTFT and drops low-frequency fields.
- **Caches**: `$WREN_CACHE_DIR` (default `~/.cache/wren`), keyed per host + transcript path, byte-offset
  incremental parsing, atomic tmp + `os.replace`. The cc ledger has `schema_ver = 2` (dedupes rows by
  `message.id`); qc/agy are `1`. Reject a cache unless `schema_ver` matches and every expected key exists.
  All Codex state paths (`state_*.sqlite`, `sessions`/rollout, and caches) derive from `CODEX_HOME`, never a hard-coded `~/.codex`; rollout fallback scans only `$CODEX_HOME/sessions/` and does not use `session_index.jsonl`. Its schema-versioned `state_*.sqlite` files are ordered by numeric version descending (unparseable names last) and probed before use (no filename-version whitelist). Test-only knobs `WREN_CODEX_GIT_IDLE_S` and `WREN_CODEX_GIT_IDLE_TTL_S` override the idle threshold and idle git TTL.
- **Installer**: copies payloads (hosts never depend on this repo), only touches `statusLine`/`plugin`
  keys and Codex TOML keys, backs up settings once to `<settings>.wren-bak` (Codex uses
  `config.toml.wren-bak` plus `.wren-codex-state.json`), is idempotent, and uninstalls only its own
  writes. A non-object `statusLine` that differs from the wren command is refused, not overwritten;
  backups/tmp files are cleaned through the resolved symlink target; the opencode `plugin` array is
  edited by JSONC lexical tokens (strings/comments/commas); relative `CODEX_HOME` is normalized to an
  absolute path. Codex TOML table identity is a key tuple (quoted dotted table names do not collide),
  dotted keys under managed tables are rejected, `check` also probes the payload directory, key paths
  allow spaces around dots, and multi-line TOML strings are scanned with quote-run delimiters. Foreign
  same-name MCP servers are restored per key (`command`/`args` raw statements; old
  `mcp_block_original` is ignored) and only the two wren-written forms count as ours. `WREN_PYTHON`
  (`off`/`auto`/absolute path) picks the cc/qc/agy/codex interpreter and bypasses pyenv shims; Codex
  uses `command` plus optional `args`, merges `env_vars` (`HERDR_SOCKET_PATH`, `HERDR_BIN_PATH`,
  `HERDR_SESSION`, `XDG_CONFIG_HOME`) into its server table, and `WREN_AGY_PYTHON` overrides agy only. When the daemon environment lacks
  `HERDR_SOCKET_PATH`/`HERDR_SESSION`, the provider falls back only to an absolute
  `XDG_CONFIG_HOME/herdr/herdr.sock` or (when XDG is empty) absolute `HOME/.config/herdr/herdr.sock`;
  a non-empty missing/directory `HERDR_SOCKET_PATH` fails without fallback, `HERDR_SESSION` suppresses
  probing, and bin fallback is PATH then `/opt/homebrew/bin/herdr` then `/usr/local/bin/herdr`;
  `env_vars` still forwards custom paths. When the socket was discovered by default, Tier 2 must
  confirm the title even for a single candidate (`terminal_title_stripped` must contain `" | "`
  and its prefix must equal `thread_name.strip()` with len >= 3); an explicit `HERDR_SOCKET_PATH`
  keeps the old Tier 1/Tier 2 behavior (single candidate accepted without title). Heuristic boundary:
  with a default-discovered socket and no agent_session, same-cwd same-name threads can still be
  mistaken; fail-closed covers missing, conflicting or ambiguous titles only.

## Tests and acceptance

```bash
bash .test_scripts/wren-test.sh                       # 214 cases; expect Total: 214  Pass: 213  Fail: 0  Skip: 1
bash .test_scripts/otter-test.sh                      # 25 cases
python3 .test_scripts/wren-ch-verify.py --fixtures    # independent CH/ctx reference (currently 48 scenarios)
python3 .test_scripts/wren-ch-verify.py --live        # read-only scan of real local sessions (24 rows)
python3 .test_scripts/wren-codex-test.py --protocol --ui --render --metrics --install --signals --bench
python3 .test_scripts/wren-ch-verify.py --fixtures --host codex
python3 .test_scripts/wren-ch-verify.py --live --host codex
python3 .test_scripts/wren-perf-bench.py              # performance/resource bench (exit 0 = all criteria met)
```

The perf bench writes 50 MiB synthetic transcripts (100 MiB for the resume group) and measures cold,
hot and +1 MiB incremental scans for cc/qc/agy, looping agy until its cache offset reaches EOF. It
checks hot/incremental CPU <= 20% of cold, peak RSS <= 40 MiB, exactly two lines with rc=0, no
orphan zombies, and re-runs the git-tree cleanup check on timeout and TERM/HUP/INT. It also verifies
that cc/qc checkpoint under a 1s host cancel, Codex rotates more than 64 thread/cwd entries without exceeding its LRU/RSS budget, and that a 50 MiB single line is skipped whole.

- Case catalog: `.test_task/wren-test.md`.
- **When adding a case**: take the next number (`T215` onwards), append a row to the catalog, and sync
  the total everywhere it appears: the header of `.test_scripts/wren-test.sh`, `docs/testing.md`,
  `INSTALL.md` and `INSTALL.zh-CN.md`, `docs/wren-card.svg` and `docs/wren-card.zh-CN.svg`, and
  `zoo-scripts/wren/README.md`.
- Fixtures must be synthetic and PII-free; the verifier asserts no paths/emails leak into fixture output.

## Performance and resource constraints

- wren must never take down a host frame: two-line output, `rc=0`, empty stderr. For the three
  statusline commands (cc, qc, agy), a host signal interrupting the process (SIGTERM/SIGHUP/SIGINT)
  reaps the git tree, emits the two-line fallback, then exits `rc=0`. The long-lived Codex MCP
  provider, so as not to corrupt the MCP stdio JSON-RPC stream, only reaps the git tree and silently
  `os._exit(0)` (see `_on_signal` in `wren-codex.py`). pi and oc are in-process plugins and have no
  signal handler.
- agy's statusline runner SIGKILLs after ~5.0s from **process creation**; wren's own hard wall clock
  is 3.0s from process creation (pyenv shim time included), enforced with `setitimer` + `killpg`.
- Transcripts are read incrementally, line by line from the cached byte offset, so memory does not
  grow with transcript size. All four transcript-reading payloads (`wren-cc.py`, `wren-qc.py`,
  `wren-agy.py`, `wren-codex.py`) skip any single line over 8 MiB; a single line whose skip exceeds 64 MiB stops the
  current scan (the offset does not advance past an over-limit line); the single-line skip limit is 64 MiB.
- **Scan budget**: cc, qc and agy stop a frame when their scan budget expires (default 0.3s for
  cc/qc, 1.0s for agy), persist the offset already read, and resume from it on the next frame. A
  large cold transcript therefore converges over several frames; until it does, cumulative counters
  and `last_*` reflect the breakpoint, not the file tail.
- git runs in its own session; reap the whole process tree with `killpg` on timeout, on
  `SIGTERM`/`SIGHUP`/`SIGINT`, and after an early exit (sweep the group after `communicate` returns;
  signal re-entry falls back to `p.wait()`), and give the child its own expiry (`alarm`) so a
  SIGKILLed parent leaves no orphan. The Codex provider additionally keeps git at ≤0.8s (cache TTL 7s while active,
  60s after 300s idle; any activity restores 7s), rollout at 0.25s, each read at ≤1.5s, SQLite in
  read-only mode sharing one 0.25s budget across state_*.sqlite (ordered by numeric version
  descending, unparseable names last; per-connection timeout/busy_timeout min(100ms, remaining)),
  sessions fallback bounded by the read deadline, and a thread lookup cache (10s hit / 2s miss; hit
  entries invalidated when SQLite files or the resolved rollout path change). Its per-cwd/thread/
  rollout/herdr LRUs are capped at 64 (the write-only tree cache was removed),
  RSS is ≤40 MiB, and after 100 reads rotating over 64 thread/cwd keys the RSS increase is ≤2 MiB.
  Codex test drivers use `start_new_session=True`, close stdin in `finally`, wait with a timeout, killpg on timeout,
  record every spawned process group, and finish with `ps -axo pgid=` assertions that no process
  (including zombies) remains in those groups, plus zero residual children and zero newly-created zombies.
- Python payloads must stay Python 3.8-compatible (no `match`, no PEP 604 `|` types, no
  `str.removeprefix`, etc.).
- The installer and shell tests must keep working under macOS system bash 3.2: quote `${var}` before
  non-ASCII text, do not use `\u` escapes inside `$'...'`, and avoid bash-4-only features.

## Contribution rules

- Conventional Commits (`fix(wren):`, `feat(otter):`, `docs:`, `test(wren):`).
- Touch only the affected tool's directory and its direct tests/docs. Do not edit unrelated tools.
- Never read or write a user's real host config in tests: redirect every settings path into a
  `mktemp -d` sandbox (`CLAUDE_SETTINGS`, `QODER_SETTINGS`, `AGY_SETTINGS`, `OPENCODE_*`, `WREN_CACHE_DIR`, `CODEX_HOME`).
  `wren-test.sh`'s `new_box`, `run_wren`, and `run_wrenx` redirect `CODEX_HOME` to `$BOX/codex`; no test reads or writes the real Codex home.
- Do not commit or push unless asked.
- Any README text change must be mirrored in `docs/*.svg` (and in both languages). Render the SVGs
  (`qlmanage -t -s 1600`) and check for overflow/overlap before committing.
