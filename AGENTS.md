# AGENTS.md

Guidance for coding agents working in **cli-zoo**. Humans should read `README.md` / `README.zh-CN.md`
and `INSTALL.md` / `INSTALL.zh-CN.md`.

## What this repository is

cli-zoo is a small collection of CLI tools for terminal/agent workflows. Each tool lives under
`zoo-scripts/` as either a single script (`otter`) or a directory (`wren/`); the entry point is what
`cli-zoo-install.sh` symlinks into `$PREFIX`.
The two current tools are **otter** (tmux layout) and **wren** (two-line statusline for five agent hosts).

## Layout

| Path | Contents |
|------|----------|
| `zoo-scripts/<animal>` | One tool per name. `otter` is a single bash script; `wren` is a directory (the `wren` installer + payloads `wren-cc.py`, `wren-pi.ts`, `wren-qc.py`, `wren-oc.tsx`/`wren-oc.ts`, `wren-agy.py` + its `README.md`). |
| `cli-zoo-install.sh` / `cli-zoo-uninstall.sh` | Install/uninstall the `$PREFIX` symlinks. They do not wire host configs; wren does that itself via `wren install`. |
| `.test_scripts/` | Shell test suites (`otter-test.sh`, `wren-test.sh`), the independent CH/ctx verifier (`wren-ch-verify.py`) and its fixtures (`wren-ch-fixtures/`). |
| `.test_task/` | Human-readable case catalog for each suite (`wren-test.md`); add a row for every new case. |
| `docs/` | `testing.md` (test overview) and the four SVGs used by the READMEs (`wren-card*.svg`, `wren-preview*.svg`). `docs/superpowers/plans/` holds working plans, not user docs. |
| Root `README*.md`, `INSTALL*.md` | English is the default; the `.zh-CN` files are translations and must stay in sync. |

## wren architecture and data rules

- **Five hosts**: Claude Code (`cc`), pi (`pi`), Qoder CLI (`qc`), opencode (`oc`), Antigravity CLI (`agy`).
  cc/qc/agy are statusline commands (stdin JSON → stdout text); pi is an in-process TS extension;
  oc is an in-process TUI plugin with no narrow tier.
- **Output contract**: exactly two lines, `rc=0`, empty stderr, on every path (including broken pipes
  and malformed payloads). Any fallback must still print two lines.
- **CH (cache hit rate)**: the most recent *valid* request, not the session cumulative.
  `cache_read / (input + cache_read + cache_creation)` for cc/agy/pi/oc; qc divides by
  `input_tokens` alone because qoder's input already includes cache. Display rules: hide if the
  session never had cache activity; show `CH0.00%` when the selected request has `cache_read == 0`;
  otherwise two decimals, clamped to `[0, 100]`.
- **ctx%**: recent valid request prompt ÷ window, taking exact values first
  (`current_usage` / `total_input_tokens`), then compaction `postTokens`, then the transcript's last
  valid request, then `used_percentage` only where the host documents it. cc/qc/agy clamp to
  `[0, 100]` (ruling D10); qc's integer `used_percentage` is not zero-padded (`23%/1M`).
- **Tiers**: terminal width ≥66 renders wide; ≤65 renders narrow for cc/pi/agy
  (qc needs `WREN_QC_NARROW=1`, oc has none). Narrow keeps CH/TTFT and drops low-frequency fields.
- **Caches**: `$WREN_CACHE_DIR` (default `~/.cache/wren`), keyed per host + transcript path, byte-offset
  incremental parsing, atomic tmp + `os.replace`. The cc ledger has `schema_ver = 2` (dedupes rows by
  `message.id`); qc/agy are `1`. Reject a cache unless `schema_ver` matches and every expected key exists.
- **Installer**: copies payloads (hosts never depend on this repo), only touches `statusLine`/`plugin`
  keys, backs up settings once to `<settings>.wren-bak`, is idempotent, and uninstalls only its own
  writes. `WREN_PYTHON` (`off`/`auto`/absolute path) picks the cc/qc/agy interpreter and bypasses
  pyenv shims; `WREN_AGY_PYTHON` overrides it for agy only.

## Tests and acceptance

```bash
bash .test_scripts/wren-test.sh                       # 207 cases; expect Total: 207  Pass: 206  Fail: 0  Skip: 1
bash .test_scripts/otter-test.sh                      # 25 cases
python3 .test_scripts/wren-ch-verify.py --fixtures    # independent CH/ctx reference (currently 48 scenarios)
python3 .test_scripts/wren-ch-verify.py --live        # read-only scan of real local sessions (24 rows)
python3 .test_scripts/wren-perf-bench.py              # performance/resource bench (exit 0 = all criteria met)
```

The perf bench writes 50 MiB synthetic transcripts (100 MiB for the resume group) and measures cold,
hot and +1 MiB incremental scans for cc/qc/agy, looping agy until its cache offset reaches EOF. It
checks hot/incremental CPU <= 20% of cold, peak RSS <= 40 MiB, exactly two lines with rc=0, no
orphan zombies, and re-runs the git-tree cleanup check on timeout and TERM/HUP/INT. It also verifies
that cc/qc checkpoint under a 1s host cancel and that a 50 MiB single line is skipped whole.

- Case catalog: `.test_task/wren-test.md`.
- **When adding a case**: take the next number (`T208` onwards), append a row to the catalog, and sync
  the total everywhere it appears: the header of `.test_scripts/wren-test.sh`, `docs/testing.md`,
  `INSTALL.md` and `INSTALL.zh-CN.md`, `docs/wren-card.svg` and `docs/wren-card.zh-CN.svg`, and
  `zoo-scripts/wren/README.md`.
- Fixtures must be synthetic and PII-free; the verifier asserts no paths/emails leak into fixture output.

## Performance and resource constraints

- wren must never take down a host frame: two-line output, `rc=0`, empty stderr. For the three
  statusline commands (cc, qc, agy) this includes a host signal interrupting the process
  (SIGTERM/SIGHUP/SIGINT): the handler reaps the git tree and emits the two-line fallback before
  exiting with `rc=0`. pi and oc are in-process plugins and have no signal handler.
- agy's statusline runner SIGKILLs after ~5.0s from **process creation**; wren's own hard wall clock
  is 3.0s from process creation (pyenv shim time included), enforced with `setitimer` + `killpg`.
- Transcripts are read incrementally, line by line from the cached byte offset, so memory does not
  grow with transcript size. All three transcript-reading payloads (`wren-cc.py`, `wren-qc.py`,
  `wren-agy.py`) skip any single line over 8 MiB; a single line whose skip exceeds 64 MiB stops the
  current scan (the offset does not advance past an over-limit line).
- **Scan budget**: cc, qc and agy stop a frame when their scan budget expires (default 0.3s for
  cc/qc, 1.0s for agy), persist the offset already read, and resume from it on the next frame. A
  large cold transcript therefore converges over several frames; until it does, cumulative counters
  and `last_*` reflect the breakpoint, not the file tail.
- git runs in its own session; reap the whole process tree with `killpg` on timeout and on
  `SIGTERM`/`SIGHUP`/`SIGINT`, and give the child its own expiry (`alarm`) so a SIGKILLed parent
  leaves no orphan.
- Python payloads must stay Python 3.8-compatible (no `match`, no PEP 604 `|` types, no
  `str.removeprefix`, etc.).
- The installer and shell tests must keep working under macOS system bash 3.2: quote `${var}` before
  non-ASCII text, do not use `\u` escapes inside `$'...'`, and avoid bash-4-only features.

## Contribution rules

- Conventional Commits (`fix(wren):`, `feat(otter):`, `docs:`, `test(wren):`).
- Touch only the affected tool's directory and its direct tests/docs. Do not edit unrelated tools.
- Never read or write a user's real host config in tests: redirect every settings path into a
  `mktemp -d` sandbox (`CLAUDE_SETTINGS`, `QODER_SETTINGS`, `AGY_SETTINGS`, `OPENCODE_*`, `WREN_CACHE_DIR`).
- Do not commit or push unless asked.
- Any README text change must be mirrored in `docs/*.svg` (and in both languages). Render the SVGs
  (`qlmanage -t -s 1600`) and check for overflow/overlap before committing.
