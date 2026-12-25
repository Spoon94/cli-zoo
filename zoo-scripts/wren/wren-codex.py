#!/usr/bin/env python3
"""wren statusline provider for Codex CLI (newline-delimited MCP over stdio).

Codex 0.177 exposes a statusline through an experimental MCP provider:
`tools/list` advertises one `statusline` entrypoint and `resources/read`
receives the current snapshot in `_meta["com.openai/codex-statusline-state"]`.
The reply is a JSON UI tree limited to two rows.

Protocol errors (parse/invalid request/unknown method/bad parameters) become
JSON-RPC errors; any data fault is swallowed and produces the previous tree or
the minimal two-line tree instead. stdout carries only JSON-RPC replies and
every reply is flushed. stdin EOF, a broken stdout pipe and SIGTERM/SIGHUP/
SIGINT all clean up the git process tree and exit with rc=0 and an empty stderr.
"""
import datetime
import glob
import json
import math
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import unicodedata
from collections import OrderedDict
from urllib.parse import quote

URI = "ui://wren-statusline/footer"
SERVER_NAME = "wren-statusline"
PROTOCOL_VERSION = "2025-06-18"
STATE_META_KEY = "com.openai/codex-statusline-state"

# Codex UI tree hard limits (statusline.d.ts / ui_tree.rs).
MAX_TREE_BYTES = 64 * 1024       # JSON-encoded tree
MAX_LEAF_BYTES = 16 * 1024       # UTF-8 bytes across all string leaves
MAX_NODES = 256                  # non-null nodes
MAX_DEPTH = 16                   # root depth is 0
MAX_FIELD_BYTES = 4096           # per rendered field, leaves room for the rest
LINE_MAX_CELLS = 120             # display cells per rendered row (no width channel)
CODEX_FOOTER_MARGIN_CELLS = 2    # host footer internal padding reserve
NARROW_MAX_COLS = 65             # <= 65 narrow, >= 66 wide (same as cc/qc/agy)

# Runtime resource limits.
READ_BUDGET_S = 1.5              # whole resources/read handling
GIT_TIMEOUT_S = 0.8              # single git status child
GIT_TTL_S = 7.0                  # per-cwd git result cache (active)
GIT_IDLE_AFTER_S = 300.0         # no activity for this long -> idle git TTL
GIT_TTL_IDLE_S = 60.0            # per-cwd git cache TTL while idle
THREAD_CACHE_HIT_S = 10.0        # resolved thread lookup cache TTL
THREAD_CACHE_MISS_S = 2.0        # unresolved thread lookup cache TTL
HERDR_BUDGET_S = 0.25            # shared agent list + pane layout budget
HERDR_FAIL_BACKOFF_S = 5.0       # negative cache after herdr failure
HERDR_TTL_S = 5.0                # positive herdr result cache TTL
_THINK_SHORT = {"xhigh": "xh", "high": "hi", "medium": "med",
                "low": "low", "max": "max"}
REAP_TIMEOUT_S = 0.5             # wait after killpg
LRU_CAPACITY = 64                # thread and cwd state
MAX_STDIN_LINE = 8 * 1024 * 1024  # single JSON-RPC input line
ROLLOUT_BUDGET_S = 0.25           # rollout scan slice inside one resources/read
SQLITE_BUDGET_S = 0.25            # shared budget across all state_*.sqlite lookups
MAX_LINE = 8 * 1024 * 1024        # rollout single-line cap: skip longer lines
MAX_SKIP = 64 * 1024 * 1024       # single-line skip limit; stop scanning past it

ALLOWED_COLORS = frozenset((
    "primary", "surface", "accent",
    "black", "red", "green", "yellow", "blue", "magenta", "cyan", "white",
    "status-model", "status-path", "status-branch", "status-state",
    "status-usage", "status-limit", "status-metadata", "status-mode",
    "status-thread", "status-progress",
))

TOOL = {
    "name": "statusline",
    "title": "wren statusline",
    "description": "Show the wren two-line footer for the current Codex thread.",
    "inputSchema": {"type": "object", "properties": {}},
    "_meta": {
        "openai/ui": {
            "entrypoints": [{"type": "statusline", "resourceUri": URI}]
        }
    },
}
RESOURCE = {"name": "footer", "uri": URI, "mimeType": "application/json"}

# Field cleaners aligned with wren-agy.py's _clean_text:
# CSI / OSC / other ESC sequences stripped whole; bidi controls U+202A-202E,
# U+2066-2069 and U+200B removed; U+0085/U+2028/U+2029 flattened to a space;
# Cc control characters removed; ZWNJ/ZWJ preserved; final strip.
_ESC_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"              # CSI
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"   # OSC
    r"|\x1b[@-Z\\-_]"                       # other two-character ESC sequences
)
_BIDI_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069\u200b]")

# ---- git process and caches ----
_SH_FAILED = object()   # sh() sentinel: timeout or spawn exception (not a normal exit)
_GIT = None
_GIT_CACHE = None
_ROLLOUT_STATE = None
_LAST_TREE = None
_THREAD_CACHE = None
_HERDR_CACHE = None
_LAST_ACTIVITY = time.monotonic()
_LAST_USAGE_SIG = object()
_UNSET = object()


class _LRU(object):
    """Small OrderedDict LRU used for per-cwd and per-thread in-memory state."""

    def __init__(self, capacity):
        self.capacity = capacity
        self.data = OrderedDict()

    def get(self, key):
        if key not in self.data:
            return None
        value = self.data.pop(key)
        self.data[key] = value
        return value

    def put(self, key, value):
        if key in self.data:
            del self.data[key]
        self.data[key] = value
        while len(self.data) > self.capacity:
            self.data.popitem(last=False)

    def __len__(self):
        return len(self.data)


def _default_cache():
    cod = os.environ.get("CODEX_HOME")
    if cod:
        return cod
    try:
        home = os.path.expanduser("~")
    except Exception:
        home = os.environ.get("HOME") or "/tmp"
    return os.path.join(home, ".codex")


_CODEX_HOME = _default_cache()
_CODEX_HOME_REAL = os.path.realpath(_CODEX_HOME)


def _clean_text(v):
    """Sanitize any text field entering the UI tree (including git branch)."""
    if not isinstance(v, str) or not v:
        return ""
    s = _ESC_RE.sub("", v)
    s = _BIDI_RE.sub("", s)
    s = s.replace("\u0085", " ").replace("\u2028", " ").replace("\u2029", " ")
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Cc")
    return s.strip()


def _clip_utf8(text, max_bytes):
    """Truncate to at most max_bytes of UTF-8 without splitting a code point."""
    if max_bytes <= 0:
        return ""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    cut = raw[:max_bytes]
    while cut:
        try:
            return cut.decode("utf-8")
        except UnicodeDecodeError:
            cut = cut[:-1]
    return ""


def _dwidth(s):
    w = 0
    for ch in s:
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def _slice_cells(s, maxw):
    out, w = [], 0
    for ch in s:
        cw = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if w + cw > maxw:
            break
        out.append(ch)
        w += cw
    return "".join(out)


def _fold_home(path):
    try:
        home = os.path.expanduser("~")
    except Exception:
        home = ""
    home = home.rstrip("/") if home and home != "~" else ""
    if home and (path == home or path.startswith(home + "/")):
        return "~" + path[len(home):]
    return path


def fmt(n):
    if n < 1000:
        return str(n)
    if n < 1_000_000:
        k = round(n / 1000)
        if k >= 1000:
            return "%.1fM" % (n / 1_000_000)
        return "%dK" % k
    m = n / 1_000_000
    return "%.0fM" % m if m == int(m) else "%.1fM" % m


def _num_int(v):
    """Non-negative integer from JSON number; None for wrong types/bool/non-finite."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if not math.isfinite(v):
        return None
    return max(0, int(v))


def _num_float(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if not math.isfinite(v):
        return None
    return float(v)


# ---- git subprocess with its own process group ----

def _kill_git():
    """Kill the whole git process tree (killpg) and reap it; never leave orphans."""
    p = _GIT
    if p is None:
        return
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except Exception:
        if p.poll() is None:
            try:
                p.kill()
            except Exception:
                pass
    if p.poll() is None:
        try:
            p.communicate(timeout=REAP_TIMEOUT_S)
        except Exception:
            try:
                p.wait(timeout=0.2)
            except Exception:
                pass


def _sweep_git_group(p):
    """Kill any processes left in the git process group after the leader
    exited (early-exit git can fork grandchildren); ESRCH is ignored."""
    if p is None or not hasattr(os, "killpg"):
        return
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except Exception:
        pass


def _git_child_setup(timeout):
    """Run in the forked child before exec: alarm(int(timeout)+1) expires git
    even if the parent is SIGKILLed. Any error must not block git start."""
    try:
        signal.alarm(max(1, int(timeout) + 1))
    except Exception:
        pass


def sh(args, timeout, env=None, check_rc=False):
    """Run a child in its own session; timeout/exception kills the whole tree
    and returns the _SH_FAILED sentinel so callers can tell it apart from a
    normal exit (including a fast non-repo exit with rc 128 and empty stdout).
    env is an optional explicit environment whitelist; check_rc also maps a
    non-zero exit code to _SH_FAILED."""
    global _GIT
    p = None
    try:
        kwargs = {"start_new_session": True} if hasattr(os, "killpg") else {}
        kwargs["preexec_fn"] = lambda: _git_child_setup(timeout)
        if env is not None:
            kwargs["env"] = env
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, **kwargs)
        _GIT = p
        out, _ = p.communicate(timeout=timeout)
        _sweep_git_group(p)
        if check_rc and p.returncode != 0:
            return _SH_FAILED
        return out.strip()
    except subprocess.TimeoutExpired:
        _kill_git()
        return _SH_FAILED
    except Exception:
        _kill_git()
        return _SH_FAILED
    finally:
        _GIT = None


def _parse_git(out):
    if not out:
        return None
    branch = ""
    ab = ""
    added = modified = deleted = 0
    for ln in out.splitlines():
        if ln.startswith("# branch.head "):
            head = ln[len("# branch.head "):].strip()
            branch = "" if head == "(detached)" else _clean_text(head)
        elif ln.startswith("# branch.ab "):
            parts = ln[len("# branch.ab "):].split()
            if len(parts) == 2:
                ab = "↑%s↓%s" % (parts[0].lstrip("+"), parts[1].lstrip("-"))
        elif ln.startswith("? "):
            added += 1
        elif ln[:2] in ("1 ", "2 ", "u "):
            xy = ln.split(" ", 2)[1]
            if xy[0] == "A":
                added += 1
            elif "D" in xy:
                deleted += 1
            else:
                modified += 1
    marks = []
    if added:
        marks.append("+%d" % added)
    if deleted:
        marks.append("~%d" % deleted)
    if modified:
        marks.append("✱%d" % modified)
    dmg = " ".join(marks)
    text = " ".join(x for x in (branch, ab, dmg) if x)
    if not text:
        return None
    return {"branch": branch, "ab": ab, "dmg": dmg, "text": text}


def _env_float(name, default, lo, hi):
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(v):
        return default
    return min(hi, max(lo, v))


def _git_idle_after_s():
    return _env_float("WREN_CODEX_GIT_IDLE_S", GIT_IDLE_AFTER_S, 0.01, 3600.0)


def _git_idle_ttl_s():
    return _env_float("WREN_CODEX_GIT_IDLE_TTL_S", GIT_TTL_IDLE_S, 0.01, 3600.0)


def _get_git(cwd, deadline):
    """Per-cwd cache (LRU 64); TTL 7s while active, 60s after idle; respects
    the read deadline; skips if cwd is not a directory and reuses a stale
    cached value when budget is short."""
    global _GIT_CACHE
    if _GIT_CACHE is None:
        _GIT_CACHE = _LRU(LRU_CAPACITY)
    entry = _GIT_CACHE.get(cwd)
    now = time.monotonic()
    idle = (now - _LAST_ACTIVITY) > _git_idle_after_s()
    ttl = _git_idle_ttl_s() if idle else GIT_TTL_S
    if entry is not None and now - entry[0] < ttl:
        return entry[1]
    stale = entry[1] if entry is not None else None
    remaining = deadline - time.monotonic()
    if remaining <= 0.02:
        return stale
    try:
        if not isinstance(cwd, str) or not cwd or not os.path.isdir(cwd):
            return None
    except Exception:
        return None
    timeout = min(GIT_TIMEOUT_S, remaining)
    out = sh(["git", "-C", cwd, "status", "--porcelain=v2", "--branch"], timeout)
    if out is _SH_FAILED:
        # Timeout/exception: do NOT stamp the cache (a transient timeout must
        # not hide git for 7s). Keep any stale value; the next read retries.
        return stale
    result = _parse_git(out)
    _GIT_CACHE.put(cwd, (time.monotonic(), result))
    return result


# ---- rollout / SQLite history (all paths anchored at CODEX_HOME) ----

def _q2(x):
    return float(round(x + 1e-12, 2))


def fmt_ttft(ms):
    if ms < 10_000:
        return "TTFT %.1fs" % (ms / 1000.0)
    total = (int(ms) + 500) // 1000
    if total < 60:
        return "TTFT %ds" % total
    if total < 3600:
        return "TTFT %dm%02ds" % (total // 60, total % 60)
    h = total // 3600
    if h > 99:
        return "TTFT 99h+"
    return "TTFT %dh%02dm" % (h, (total % 3600) // 60)


def fmt_duration(ms):
    s = ms // 1000
    h = s // 3600
    if h > 99:
        return "99h+"
    if h > 0:
        return "%dh%dm" % (h, (s % 3600) // 60)
    return "%dm" % (s // 60)


def _parse_iso_ts(value):
    if not isinstance(value, str):
        return None
    t = value.strip()
    if not t:
        return None
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    t = re.sub(r"\.(\d{6})\d+", r".\1", t)
    try:
        dt = datetime.datetime.fromisoformat(t)
    except Exception:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    try:
        return dt.timestamp()
    except Exception:
        return None


def _state_db_key(path):
    """Order state_<version>.sqlite by numeric version descending; names
    without a numeric version sort last."""
    base = os.path.basename(path)
    m = re.match(r"^state_(\d+)\.sqlite$", base)
    if m:
        return (0, -int(m.group(1)), base)
    return (1, 0, base)


def _sqlite_thread(thread_id, deadline):
    """Read-only lookup in $CODEX_HOME/state_*.sqlite under a shared 0.25s
    budget. Each database probes PRAGMA table_info(threads): a missing table
    or rollout_path column is skipped; missing optional columns become None.
    Busy/wait time is bounded by min(0.1, remaining) per connection; no
    negative cache is written."""
    if not isinstance(thread_id, str) or not thread_id:
        return {}
    try:
        dbs = sorted(glob.glob(os.path.join(_CODEX_HOME, "state_*.sqlite")),
                     key=_state_db_key)
    except Exception:
        dbs = []
    stage_deadline = min(deadline, time.monotonic() + SQLITE_BUDGET_S)
    for db in dbs:
        now = time.monotonic()
        if now >= stage_deadline:
            break
        rem = stage_deadline - now
        try:
            uri = "file:%s?mode=ro" % quote(db)
            con = sqlite3.connect(uri, uri=True, timeout=min(0.1, rem))
            try:
                busy_ms = max(1, min(100, int(rem * 1000)))
                con.execute("PRAGMA busy_timeout=%d" % busy_ms)
                try:
                    cols = set(row[1] for row in
                               con.execute("PRAGMA table_info(threads)"))
                except Exception:
                    cols = set()
                if "rollout_path" not in cols:
                    continue
                fields = ["rollout_path"]
                for name in ("cwd", "model", "reasoning_effort",
                             "created_at_ms"):
                    if name in cols:
                        fields.append(name)
                if time.monotonic() >= stage_deadline:
                    break
                row = con.execute(
                    "SELECT %s FROM threads WHERE id=?" % ", ".join(fields),
                    (thread_id,)).fetchone()
                if not row:
                    continue
                data = {"rollout_path": row[0], "cwd": None, "model": None,
                        "reasoning_effort": None, "created_at_ms": None}
                for idx, name in enumerate(fields[1:], start=1):
                    data[name] = row[idx]
                return data
            finally:
                con.close()
        except Exception:
            continue
    return {}


def _rollout_in_codex_home(path):
    """True only if realpath(path) lies under realpath(CODEX_HOME)+sep and
    the target is an existing file. Symlinked CODEX_HOME still matches."""
    try:
        if not isinstance(path, str) or not path:
            return False
        base = _CODEX_HOME_REAL
        real = os.path.realpath(path)
        return (real.startswith(base + os.sep)
                and os.path.isfile(real))
    except Exception:
        return False


def _scan_sessions(thread_id, deadline):
    """Bounded scan of $CODEX_HOME/sessions for rollout-*-<thread id>.jsonl,
    stopping at the read deadline. Candidate paths are sorted newest-looking
    first (reverse path order; rollout filenames embed ISO timestamps) before
    stat-ing them, so a deadline hit returns the newest candidate inspected
    rather than an arbitrary partial best."""
    if not isinstance(thread_id, str) or not thread_id:
        return None
    root = os.path.join(_CODEX_HOME, "sessions")
    if not os.path.isdir(root):
        return None
    stop_at = deadline - 0.25      # leave headroom for render after the scan
    suffix = "-" + thread_id + ".jsonl"
    cands = []
    dirs = 0
    files_seen = 0
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            if time.monotonic() >= stop_at:
                break
            dirs += 1
            if dirs > 512:
                break
            rel = os.path.relpath(dirpath, root)
            depth = 0 if rel == "." else rel.count(os.sep) + 1
            if depth > 8:
                dirnames[:] = []
                continue
            for fn in filenames:
                files_seen += 1
                if files_seen > 4096:
                    break
                if fn.startswith("rollout-") and fn.endswith(suffix):
                    cands.append(os.path.join(dirpath, fn))
            if files_seen > 4096:
                break
    except Exception:
        pass
    best = None
    best_m = 0.0
    for path in sorted(cands, reverse=True):
        if time.monotonic() >= stop_at:
            break
        try:
            mt = os.path.getmtime(path)
        except OSError:
            continue
        if best is None or mt > best_m:
            best = path
            best_m = mt
    return best

def _sqlite_sig():
    out = []
    try:
        for db in sorted(glob.glob(os.path.join(_CODEX_HOME, "state_*.sqlite")),
                         key=_state_db_key):
            try:
                st = os.stat(db)
                out.append((db, st.st_mtime_ns, st.st_size))
            except OSError:
                out.append((db, None, None))
    except Exception:
        pass
    return tuple(out)


def _rollout_sig(path):
    """Identity signature of a resolved rollout path; rename/delete/replace
    changes it so the thread lookup cache invalidates immediately."""
    if not isinstance(path, str) or not path:
        return None
    try:
        rp = os.path.realpath(path)
        st = os.stat(rp)
        return (rp, st.st_dev, st.st_ino)
    except OSError:
        return None


def _resolve_thread(thread_id, deadline):
    global _THREAD_CACHE
    if _THREAD_CACHE is None:
        _THREAD_CACHE = _LRU(LRU_CAPACITY)
    if not isinstance(thread_id, str) or not thread_id:
        return {"rollout_path": None, "cwd": None, "model": None,
                "reasoning_effort": None, "created_at_ms": None}
    entry = _THREAD_CACHE.get(thread_id)
    now = time.monotonic()
    if entry is not None:
        ts, cached, found, sig, rsig = entry
        ttl = THREAD_CACHE_HIT_S if found else THREAD_CACHE_MISS_S
        if now - ts < ttl and (not found or (
                sig == _sqlite_sig()
                and rsig == _rollout_sig(cached.get("rollout_path")))):
            return dict(cached)
    info = {"rollout_path": None, "cwd": None, "model": None,
            "reasoning_effort": None, "created_at_ms": None}
    info.update(_sqlite_thread(thread_id, deadline))
    path = info.get("rollout_path")
    if not _rollout_in_codex_home(path):
        path = None
    if path is None:
        found = _scan_sessions(thread_id, deadline)
        info["rollout_path"] = found if _rollout_in_codex_home(found) else None
    else:
        info["rollout_path"] = path
    hit = any(v is not None for v in info.values())
    _THREAD_CACHE.put(thread_id, (time.monotonic(), dict(info), hit,
                                  _sqlite_sig(),
                                  _rollout_sig(info.get("rollout_path"))))
    return info


def _new_rollout_state(thread_id):
    return {"thread_id": thread_id, "offset": 0, "last": None,
            "cum": None, "session_cr": 0, "session_cw": 0,
            "compactions": 0, "post_tokens": None, "ttft_ms": None,
            "first_ts": None, "window_tc": None, "window_ts": None,
            "st_dev": None, "st_ino": None, "st_mtime_ns": None,
            "head": None}


def _usage_counts(u):
    """Validate a request usage dict: non-negative numbers, input > 0 and
    input >= cached + cache_write. Returns int counts or None."""
    if not isinstance(u, dict):
        return None
    vals = {}
    for k in ("input_tokens", "cached_input_tokens",
              "cache_write_input_tokens", "output_tokens"):
        v = u.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        if not math.isfinite(v) or v < 0:
            return None
        vals[k] = int(v)
    for k in ("reasoning_output_tokens", "total_tokens"):
        if k in u:
            v = u[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return None
            if not math.isfinite(v) or v < 0:
                return None
    if vals["input_tokens"] <= 0:
        return None
    if vals["input_tokens"] < (vals["cached_input_tokens"]
                               + vals["cache_write_input_tokens"]):
        return None
    return vals


def _totals_counts(u):
    if not isinstance(u, dict):
        return None
    out = {}
    for k in ("input_tokens", "cached_input_tokens",
              "cache_write_input_tokens", "output_tokens"):
        v = u.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        if not math.isfinite(v) or v < 0:
            return None
        out[k] = int(v)
    return out


def _apply_usage(st, req_raw, tot_raw):
    req = _usage_counts(req_raw)
    if req is None:
        return
    st["last"] = {"input": req["input_tokens"],
                  "cached": req["cached_input_tokens"],
                  "cw": req["cache_write_input_tokens"],
                  "output": req["output_tokens"]}
    tot = _totals_counts(tot_raw)
    if tot is not None:
        st["cum"] = {"input": tot["input_tokens"],
                     "cached": tot["cached_input_tokens"],
                     "cw": tot["cache_write_input_tokens"],
                     "output": tot["output_tokens"]}
        st["session_cr"] = tot["cached_input_tokens"]
        st["session_cw"] = tot["cache_write_input_tokens"]


def _pos_number(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if not math.isfinite(v) or v <= 0:
        return None
    return int(v) if isinstance(v, int) else float(v)


def _apply_rollout_line(st, line):
    try:
        rec = json.loads(line.decode("utf-8", "ignore"))
    except Exception:
        return
    if not isinstance(rec, dict):
        return
    rtype = rec.get("type")
    payload = rec.get("payload")
    if rtype == "session_meta":
        if isinstance(payload, dict) and st.get("first_ts") is None:
            ts = _parse_iso_ts(payload.get("timestamp"))
            if ts is not None:
                st["first_ts"] = ts
        return
    if rtype == "compacted":
        st["compactions"] = st.get("compactions", 0) + 1
        pt = None
        if isinstance(payload, dict):
            cand = payload.get("postTokens")
            if isinstance(cand, int) and not isinstance(cand, bool) and cand >= 0:
                pt = cand
            else:
                cm = payload.get("compactMetadata")
                if isinstance(cm, dict):
                    cand = cm.get("postTokens")
                    if isinstance(cand, int) and not isinstance(cand, bool) and cand >= 0:
                        pt = cand
        if pt is not None:
            st["post_tokens"] = pt
        return
    if rtype == "token_usage_record":
        if not isinstance(payload, dict):
            return
        tot_raw = payload.get("thread_token_usage")
        if not isinstance(tot_raw, dict):
            tot_raw = payload.get("turn_token_usage")
        _apply_usage(st, payload.get("usage"), tot_raw)
        return
    if rtype == "event_msg" and isinstance(payload, dict):
        ptype = payload.get("type")
        if ptype == "token_count":
            info = payload.get("info")
            if isinstance(info, dict):
                win = _pos_number(info.get("model_context_window"))
                if win is not None:
                    st["window_tc"] = win
                _apply_usage(st, info.get("last_token_usage"),
                             info.get("total_token_usage"))
        elif ptype == "task_started":
            win = _pos_number(payload.get("model_context_window"))
            if win is not None:
                st["window_ts"] = win
        elif ptype == "task_complete":
            ms = payload.get("time_to_first_token_ms")
            if isinstance(ms, bool) or not isinstance(ms, (int, float)):
                return
            if math.isfinite(ms) and ms >= 0:
                st["ttft_ms"] = int(ms)


def _scan_rollout(path, thread_id, deadline):
    """Incremental 256 KiB rollout scan up to the per-read slice deadline."""
    global _ROLLOUT_STATE, _LAST_ACTIVITY
    if _ROLLOUT_STATE is None:
        _ROLLOUT_STATE = _LRU(LRU_CAPACITY)
    st = _ROLLOUT_STATE.get(path)
    if st is None or st.get("thread_id") != thread_id:
        st = _new_rollout_state(thread_id)
        _ROLLOUT_STATE.put(path, st)
    try:
        if not os.path.isfile(path):
            return st
        fst = os.stat(path)
    except OSError:
        return st
    size = fst.st_size
    prev_dev = st.get("st_dev")
    prev_ino = st.get("st_ino")
    prev_mt = st.get("st_mtime_ns")
    prev_head = st.get("head")
    head = None
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096)
    except OSError:
        head = None
    head_changed = (prev_head is not None and head is not None
                    and prev_head != b"" and not head.startswith(prev_head))
    replaced = (prev_dev is not None and prev_ino is not None
                and prev_mt is not None
                and (fst.st_dev != prev_dev or fst.st_ino != prev_ino
                     or fst.st_mtime_ns < prev_mt or head_changed))
    if replaced or st.get("offset", 0) > size:   # replaced/truncated: reset
        st = _new_rollout_state(thread_id)
        _ROLLOUT_STATE.put(path, st)
    st["st_dev"] = fst.st_dev
    st["st_ino"] = fst.st_ino
    st["st_mtime_ns"] = fst.st_mtime_ns
    if head is not None:
        st["head"] = head
    offset = st.get("offset", 0)
    if offset >= size:
        return st
    scan_deadline = min(deadline, time.monotonic() + ROLLOUT_BUDGET_S)
    consumed = offset
    try:
        with open(path, "rb") as fh:
            fh.seek(offset)
            buf = bytearray()
            skipping = False
            skip_used = 0
            while True:
                if time.monotonic() >= scan_deadline:
                    break
                data = fh.read(262144)
                if not data:
                    break
                if skipping:
                    skip_used += len(data)
                    nl = data.find(b"\n")
                    if nl < 0:
                        if skip_used >= MAX_SKIP:
                            break
                        continue
                    total = skip_used - len(data) + nl + 1
                    if total > MAX_SKIP:
                        break
                    consumed += total
                    skipping = False
                    skip_used = 0
                    data = data[nl + 1:]
                    if not data:
                        continue
                buf.extend(data)
                start = 0
                while True:
                    nl = buf.find(b"\n", start)
                    if nl < 0:
                        break
                    line = bytes(buf[start:nl])
                    consumed += nl - start + 1
                    if len(line) <= MAX_LINE:
                        _apply_rollout_line(st, line)
                    start = nl + 1
                    if time.monotonic() >= scan_deadline:
                        break
                if start:
                    del buf[:start]
                if time.monotonic() >= scan_deadline:
                    break
                if len(buf) > MAX_LINE:
                    skip_used = len(buf)
                    buf = bytearray()
                    skipping = True
                    if skip_used >= MAX_SKIP:
                        break
    except (OSError, TypeError, ValueError):
        pass
    st["offset"] = consumed
    if consumed > offset:
        _LAST_ACTIVITY = time.monotonic()
    _ROLLOUT_STATE.put(path, st)
    return st


def _ch_text(st):
    last = st.get("last")
    if not isinstance(last, dict):
        return ""
    if (st.get("session_cr", 0) + st.get("session_cw", 0)
            + last.get("cached", 0) + last.get("cw", 0)) <= 0:
        return ""
    if last.get("cached", 0) <= 0:
        return "CH0.00%"
    val = min(100.0, max(0.0, _q2(last["cached"] / float(last["input"]) * 100.0)))
    return "CH%.2f%%" % val


def _ctx_fields(st, usage):
    """ctx% per fixed order: latest request input / postTokens / snapshot
    used_tokens / snapshot used_percentage; window from token_count,
    task_started, then a positive snapshot window; hide without a window."""
    snap_ctx = usage.get("context") if isinstance(usage, dict) else None
    snap_win = None
    if isinstance(snap_ctx, dict):
        w = _pos_number(snap_ctx.get("context_window_size"))
        if w is not None:
            snap_win = w
    window = None
    if isinstance(st, dict):
        for key in ("window_tc", "window_ts"):
            w = _pos_number(st.get(key))
            if w is not None:
                window = w
                break
    if window is None:
        window = snap_win
    if not window or window <= 0:
        return ""
    if isinstance(st, dict):
        last = st.get("last")
        if isinstance(last, dict) and last.get("input", 0) > 0:
            val = min(100.0, max(0.0, last["input"] / float(window) * 100.0))
            return "%.2f%%/%s" % (val, fmt(window))
        pt = st.get("post_tokens")
        if isinstance(pt, int) and not isinstance(pt, bool) and pt >= 0:
            val = min(100.0, max(0.0, pt / float(window) * 100.0))
            return "%.2f%%/%s" % (val, fmt(window))
    if isinstance(snap_ctx, dict):
        used = _num_float(snap_ctx.get("used_tokens"))
        if used is not None:
            val = min(100.0, max(0.0, used / float(window) * 100.0))
            return "%.2f%%/%s" % (val, fmt(window))
        pct = _num_float(snap_ctx.get("used_percentage"))
        if pct is not None:
            val = min(100.0, max(0.0, pct))
            return "%.2f%%/%s" % (val, fmt(window))
    return ""


def _rollout_tokens_texts(st):
    cum = st.get("cum") if isinstance(st, dict) else None
    if not isinstance(cum, dict):
        return "", ""
    other = max(0, cum["input"] - cum["cached"] - cum["cw"])
    return "↑%s ↓%s" % (fmt(other), fmt(cum["output"])), "R%s" % fmt(cum["cached"])


def _duration_text(info, st):
    start = None
    if isinstance(info, dict):
        ms = info.get("created_at_ms")
        if isinstance(ms, (int, float)) and not isinstance(ms, bool) \
                and math.isfinite(ms) and ms > 0:
            start = float(ms) / 1000.0
    if start is None and isinstance(st, dict):
        ts = st.get("first_ts")
        if isinstance(ts, (int, float)) and math.isfinite(ts):
            start = float(ts)
    if start is None:
        return ""
    age = time.time() - start
    if not math.isfinite(age) or age < 0:
        return ""
    return fmt_duration(int(age * 1000))


# ---- UI tree construction ----

def _minimal_tree():
    return {
        "type": "col",
        "props": {"gap": 0},
        "children": [
            {
                "type": "row",
                "props": {"gap": 0, "wrap": "nowrap"},
                "children": [_text_node(["?"], "status-path")],
            },
            {
                "type": "row",
                "props": {"gap": 0, "wrap": "nowrap"},
                "children": [_text_node(["codex"], "status-model")],
            },
        ],
    }


def _text_node(parts, color):
    return {
        "type": "text",
        "props": {"maxLines": 1, "color": color},
        "children": [p for p in parts if p != ""],
    }


def _build_tree(line1, line2):
    return {
        "type": "col",
        "props": {"gap": 0},
        "children": [
            {
                "type": "row",
                "props": {"gap": 0, "wrap": "nowrap"},
                "children": [_text_node([line1], "status-path")],
            },
            {
                "type": "row",
                "props": {"gap": 0, "wrap": "nowrap"},
                "children": [_text_node([line2], "status-model")],
            },
        ],
    }


def _copy_tree(tree):
    return json.loads(json.dumps(tree, ensure_ascii=False))


def _string_leaves(node, acc):
    """Collect (container, key) pairs for rendered text leaves (strings inside
    an element's children arrays); structural strings are never clipped."""
    if isinstance(node, dict):
        children = node.get("children")
        if isinstance(children, list):
            for i, val in enumerate(children):
                if isinstance(val, str):
                    acc.append((children, i))
                else:
                    _string_leaves(val, acc)
    elif isinstance(node, list):
        for i, val in enumerate(node):
            if isinstance(val, str):
                acc.append((node, i))
            else:
                _string_leaves(val, acc)


def _tree_stats(node):
    if node is None:
        return 0, -1

    def walk(cur, depth):
        if cur is None:
            return 0, depth - 1
        if isinstance(cur, (str, int, float, bool)):
            return 1, depth
        if isinstance(cur, dict):
            nodes, deepest = 1, depth
            for val in cur.values():
                n, d = walk(val, depth + 1)
                nodes += n
                if d > deepest:
                    deepest = d
            return nodes, deepest
        if isinstance(cur, list):
            nodes, deepest = 0, depth
            for val in cur:
                if val is None:
                    continue
                n, d = walk(val, depth + 1)
                nodes += n
                if d > deepest:
                    deepest = d
            return nodes, deepest
        return 1, depth

    return walk(node, 0)


def _enforce_limits(tree):
    leaves = []
    _string_leaves(tree, leaves)
    remaining = MAX_LEAF_BYTES
    for container, key in leaves:
        val = container[key]
        size = len(val.encode("utf-8"))
        if size > remaining:
            container[key] = _clip_utf8(val, remaining)
            remaining = 0
        else:
            remaining -= size
    nodes, depth = _tree_stats(tree)
    encoded = json.dumps(tree, ensure_ascii=False)
    if (nodes > MAX_NODES or depth > MAX_DEPTH
            or len(encoded.encode("utf-8")) > MAX_TREE_BYTES):
        return _minimal_tree()
    return tree


def _fit_line(fields, max_cells, sep=" | "):
    """Join fields in display order within max_cells display cells. When over
    budget, the lowest-priority non-required field is clipped from its tail
    (removed if nothing fits) until the line fits."""
    fields = [dict(f) for f in fields if f.get("text")]
    sep_w = _dwidth(sep)

    def total_width():
        if not fields:
            return 0
        return sum(_dwidth(f["text"]) for f in fields) + sep_w * (len(fields) - 1)

    while fields:
        total = total_width()
        if total <= max_cells:
            break
        overflow = total - max_cells
        pool = [f for f in fields if not f.get("required") and f["text"]]
        if not pool:
            pool = [f for f in fields if f["text"]]
        if not pool:
            break
        lowest = min(f["priority"] for f in pool)
        victim = None
        for f in reversed(pool):
            if f["priority"] == lowest:
                victim = f
                break
        vw = _dwidth(victim["text"])
        keep = vw - overflow
        if keep <= 0:
            fields.remove(victim)
            continue
        victim["text"] = _slice_cells(victim["text"], keep)
        if not victim["text"]:
            fields.remove(victim)
    return sep.join(f["text"] for f in fields)


def _herdr_json_result(out):
    try:
        obj = json.loads(out)
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    if isinstance(obj.get("result"), dict):
        return obj["result"]
    return obj


def _herdr_lookup(thread_id, thread_name, snap_cwd, deadline):
    """Resolve the Codex pane through herdr under a shared 0.25s stage budget.

    Socket precedence: non-empty HERDR_SOCKET_PATH is authoritative (must
    exist and not be a directory; otherwise fail, no fallback); if it is
    empty but HERDR_SESSION is non-empty, fail without probing; otherwise use
    the default socket only from an absolute XDG_CONFIG_HOME
    ($XDG_CONFIG_HOME/herdr/herdr.sock) or, when XDG_CONFIG_HOME is empty,
    an absolute HOME ($HOME/.config/herdr/herdr.sock); relative/empty bases
    do not probe and a missing XDG socket never falls back to HOME. Requires
    a valid HERDR_BIN_PATH (absolute regular executable), herdr on PATH, or
    /opt/homebrew/bin/herdr then /usr/local/bin/herdr. Never spawns when no
    socket exists; passes only HERDR_SOCKET_PATH, PATH and HOME to the
    child. Candidates are codex agents whose cwd/foreground_cwd realpath
    equals wren's os.getcwd() realpath. Tier 1 matches the unique agent_session
    value equal to thread_id (Herdr Codex integration); Tier 2 is the existing
    cwd/title heuristic, rejecting candidates bound to another thread id;
    when the socket was discovered by default (no explicit HERDR_SOCKET_PATH),
    Tier 2 requires title confirmation even for a single candidate.
    Returns
    {"coords": "workspace_id:tab_id:pane_id" or "", "width": int or None}."""
    global _HERDR_CACHE
    if _HERDR_CACHE is None:
        _HERDR_CACHE = _LRU(LRU_CAPACITY)
    try:
        wren_cwd = os.path.realpath(os.getcwd())
    except Exception:
        wren_cwd = ""
    tname = thread_name.strip() if isinstance(thread_name, str) else ""
    key = (wren_cwd, thread_id if isinstance(thread_id, str) else "", tname)
    now = time.monotonic()
    entry = _HERDR_CACHE.get(key)
    if entry is not None and now < entry[0]:
        return dict(entry[1])
    fail_result = {"coords": "", "width": None}

    def _fail():
        _HERDR_CACHE.put(key, (time.monotonic() + HERDR_FAIL_BACKOFF_S,
                               dict(fail_result)))
        return dict(fail_result)

    if isinstance(snap_cwd, str) and snap_cwd.strip():
        try:
            if os.path.realpath(snap_cwd) != wren_cwd:
                return _fail()
        except Exception:
            return _fail()
    env_sock = os.environ.get("HERDR_SOCKET_PATH") or ""
    sock = ""
    socket_default = False
    if env_sock:
        if os.path.exists(env_sock) and not os.path.isdir(env_sock):
            sock = env_sock
        else:
            return _fail()
    elif (os.environ.get("HERDR_SESSION") or ""):
        return _fail()
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME") or ""
        if xdg:
            if os.path.isabs(xdg):
                cand = os.path.join(xdg, "herdr", "herdr.sock")
                if os.path.exists(cand) and not os.path.isdir(cand):
                    sock = cand
                    socket_default = True
        else:
            home = os.environ.get("HOME") or ""
            if home and os.path.isabs(home):
                cand = os.path.join(home, ".config", "herdr", "herdr.sock")
                if os.path.exists(cand) and not os.path.isdir(cand):
                    sock = cand
                    socket_default = True
        if not sock:
            return _fail()
    exe = None
    binp = os.environ.get("HERDR_BIN_PATH") or ""
    if (isinstance(binp, str) and os.path.isabs(binp)
            and os.path.isfile(binp) and os.access(binp, os.X_OK)):
        exe = binp
    else:
        found = shutil.which("herdr", path=os.environ.get("PATH", ""))
        if not (found and os.path.isfile(found) and os.access(found, os.X_OK)):
            found = None
            for cand in ("/opt/homebrew/bin/herdr", "/usr/local/bin/herdr"):
                if os.path.isfile(cand) and os.access(cand, os.X_OK):
                    found = cand
                    break
        if found:
            exe = found
    if not exe:
        return _fail()
    env = {"HERDR_SOCKET_PATH": sock,
           "PATH": os.environ.get("PATH", ""),
           "HOME": os.environ.get("HOME", "")}
    stage_deadline = min(deadline, time.monotonic() + HERDR_BUDGET_S)
    rem = stage_deadline - time.monotonic()
    if rem <= 0:
        return _fail()
    out = sh([exe, "agent", "list"], min(0.2, rem), env=env, check_rc=True)
    if out is _SH_FAILED:
        return _fail()
    res = _herdr_json_result(out)
    agents = res.get("agents") if isinstance(res, dict) else None
    if not isinstance(agents, list):
        return _fail()
    tid = thread_id if isinstance(thread_id, str) else ""
    snap_real = ""
    if isinstance(snap_cwd, str) and snap_cwd.strip():
        try:
            snap_real = os.path.realpath(snap_cwd)
        except Exception:
            snap_real = ""

    def _cwd_match(ent):
        for k in ("cwd", "foreground_cwd"):
            v = ent.get(k)
            if isinstance(v, str) and v:
                try:
                    rp = os.path.realpath(v)
                    if rp == wren_cwd and (not snap_real or rp == snap_real):
                        return True
                except Exception:
                    pass
        return False

    def _session_val(ent):
        sess = ent.get("agent_session")
        if isinstance(sess, dict):
            v = sess.get("value")
            return v if isinstance(v, str) else ""
        if isinstance(sess, str):
            return sess
        return ""

    chosen = None
    # Tier 1: exact Herdr Codex integration session identity. The thread id
    # must be globally unique in the agent list and its pane cwd must match.
    if tid:
        same = [ent for ent in agents
                if isinstance(ent, dict) and _session_val(ent) == tid]
        if len(same) > 1:
            return _fail()
        if (len(same) == 1 and same[0].get("agent") == "codex"
                and _cwd_match(same[0])):
            chosen = same[0]
    if chosen is None:
        # Tier 2: existing cwd/title heuristic. Reject candidates bound to a
        # different non-empty agent_session (shared-daemon stale env).
        candidates = []
        for ent in agents:
            if not isinstance(ent, dict) or ent.get("agent") != "codex":
                continue
            if not _cwd_match(ent):
                continue
            sv = _session_val(ent)
            if sv and sv != tid:
                continue
            candidates.append(ent)
        if not candidates:
            return _fail()
        if len(candidates) == 1 and not socket_default:
            chosen = candidates[0]
        else:
            prefixes = []
            for ent in candidates:
                title = ent.get("terminal_title_stripped")
                if not isinstance(title, str) or " | " not in title:
                    return _fail()
                p = title.split(" | ", 1)[0].strip()
                if socket_default and not p:
                    return _fail()
                prefixes.append(p)
            if len(tname) < 3:
                return _fail()
            hits = [i for i, p in enumerate(prefixes) if p == tname]
            if len(hits) != 1:
                return _fail()
            chosen = candidates[hits[0]]
    def _part(v):
        if not isinstance(v, str):
            return ""
        s = _clean_text(v)
        return s.split(":")[-1] if s else ""

    ws = _part(chosen.get("workspace_id"))
    tab = _part(chosen.get("tab_id"))
    pane = _part(chosen.get("pane_id"))
    if not ws or not tab or not pane:
        return _fail()
    coords = "%s:%s:%s" % (ws, tab, pane)
    pane_raw = chosen.get("pane_id")
    width = None
    rem = stage_deadline - time.monotonic()
    if rem > 0:
        out2 = sh([exe, "pane", "layout", "--pane", pane_raw], min(0.2, rem),
                  env=env, check_rc=True)
        if out2 is not _SH_FAILED:
            res2 = _herdr_json_result(out2)
            layout = res2.get("layout") if isinstance(res2, dict) else None
            panes = layout.get("panes") if isinstance(layout, dict) else None
            if isinstance(panes, list):
                for p in panes:
                    if not isinstance(p, dict):
                        continue
                    pid = p.get("pane_id")
                    if pid == pane_raw or (isinstance(pid, str)
                                           and pid.split(":")[-1] == pane):
                        rect = p.get("rect")
                        w = rect.get("width") if isinstance(rect, dict) else None
                        if isinstance(w, int) and not isinstance(w, bool) and w > 0:
                            width = w
                        break
    result = {"coords": coords, "width": width}
    _HERDR_CACHE.put(key, (time.monotonic() + HERDR_TTL_S, dict(result)))
    return result


def _tokens_texts(usage):
    """Return (tokens_text, r_text) from snapshot usage.total; hidden when
    usage/total is absent or not an object."""
    if not isinstance(usage, dict):
        return "", ""
    total = usage.get("total")
    if not isinstance(total, dict):
        return "", ""
    in_total = _num_int(total.get("total_input_tokens"))
    cr = _num_int(total.get("cache_read_input_tokens"))
    cw = _num_int(total.get("cache_write_input_tokens"))
    out = _num_int(total.get("output_tokens"))
    in_total = in_total or 0
    cr = cr or 0
    cw = cw or 0
    out = out or 0
    other = _num_int(total.get("other_input_tokens"))
    if other is None:
        other = max(0, in_total - cr - cw)
    return "↑%s ↓%s" % (fmt(other), fmt(out)), "R%s" % fmt(cr)


def _cost_text(usage):
    if not isinstance(usage, dict):
        return ""
    cost = usage.get("cost")
    if not isinstance(cost, dict):
        return ""
    val = _num_float(cost.get("total_cost_usd"))
    if val is None or val < 0:
        return ""
    if 0 < val < 0.005:
        return "<$0.01"
    return "$%.2f" % val


def _render_snapshot(state, deadline):
    """Render a snapshot dict; None means required fields are missing/invalid."""
    if not isinstance(state, dict):
        raise TypeError("snapshot is not an object")
    thread = state.get("thread")
    if not isinstance(thread, dict):
        return None
    global _LAST_ACTIVITY, _LAST_USAGE_SIG
    usage = thread.get("usage")
    try:
        sig = json.dumps(usage, sort_keys=True, default=str) if usage is not None else None
    except Exception:
        sig = None
    if _LAST_USAGE_SIG is _UNSET or sig != _LAST_USAGE_SIG:
        _LAST_USAGE_SIG = sig
        _LAST_ACTIVITY = time.monotonic()
    workspace = thread.get("workspace")
    snap_cwd = workspace.get("cwd") if isinstance(workspace, dict) else None
    model_obj = thread.get("model")
    if not isinstance(model_obj, dict):
        model_obj = {}
    tid = thread.get("id")
    tid = tid if isinstance(tid, str) else ""
    info = _resolve_thread(tid, deadline) if tid else {}
    raw_cwd = workspace.get("cwd") if isinstance(workspace, dict) else None
    if not isinstance(raw_cwd, str) or not _clean_text(raw_cwd):
        db_cwd = info.get("cwd")
        if isinstance(db_cwd, str):
            raw_cwd = db_cwd
    if not isinstance(raw_cwd, str):
        return None
    cwd_clean = _clean_text(raw_cwd)
    model = ""
    for key in ("display_name", "id", "provider"):
        model = _clean_text(model_obj.get(key))
        if model:
            break
    if not model:
        model = _clean_text(info.get("model"))
    if not cwd_clean or not model:
        return None
    reasoning = _clean_text(model_obj.get("reasoning_level"))
    if not reasoning:
        reasoning = _clean_text(thread.get("reasoning_level"))
    if not reasoning:
        reasoning = _clean_text(info.get("reasoning_effort"))

    rst = None
    rpath = info.get("rollout_path")
    if tid and isinstance(rpath, str) and rpath:
        rst = _scan_rollout(rpath, tid,
                            min(deadline, time.monotonic() + ROLLOUT_BUDGET_S))
    ch_text = ""
    cp_text = ""
    ttft_text = ""
    if rst is not None:
        ch_text = _ch_text(rst)
        compactions = rst.get("compactions", 0)
        if compactions > 0:
            cp_text = "CP%d" % compactions
        if rst.get("ttft_ms") is not None:
            ttft_text = fmt_ttft(rst["ttft_ms"])
    usage = thread.get("usage")
    ctx_text = _ctx_fields(rst, usage)
    tokens_text, r_text = _tokens_texts(usage)
    if not tokens_text and rst is not None:
        tokens_text, r_text = _rollout_tokens_texts(rst)
    cost_text = _cost_text(usage)
    duration = _duration_text(info, rst)
    cwd_display = _clip_utf8(_fold_home(cwd_clean), MAX_FIELD_BYTES)
    model = _clip_utf8(model, MAX_FIELD_BYTES)
    reasoning = _clip_utf8(reasoning, MAX_FIELD_BYTES)
    model_text = model + (" · " + reasoning if reasoning else "")

    herdr_info = _herdr_lookup(tid, thread.get("name"), snap_cwd, deadline)
    herdr = _clip_utf8(herdr_info.get("coords") or "", MAX_FIELD_BYTES)
    pane_width = herdr_info.get("width")
    if (isinstance(pane_width, int) and not isinstance(pane_width, bool)
            and pane_width > 0):
        line_cells = max(1, min(LINE_MAX_CELLS,
                                pane_width - CODEX_FOOTER_MARGIN_CELLS))
        narrow = pane_width <= NARROW_MAX_COLS
    else:
        line_cells = LINE_MAX_CELLS
        narrow = False

    git_text = ""
    if raw_cwd:
        g = _get_git(raw_cwd, deadline)
        if g and g.get("text"):
            git_text = _clip_utf8(g["text"], MAX_FIELD_BYTES)

    if narrow:
        line1 = _fit_line([
            {"key": "cwd", "text": cwd_display, "priority": 90},
            {"key": "git", "text": git_text, "priority": 60},
            {"key": "herdr", "text": herdr, "priority": 40},
            {"key": "badge", "text": "codex", "priority": 100, "required": True},
        ], line_cells)
        n_fields = []
        head = ""
        if tokens_text:
            ps = tokens_text.split()
            if (len(ps) == 2 and ps[0].startswith("↑")
                    and ps[1].startswith("↓")):
                head = ps[0][1:] + "/" + ps[1][1:]
            else:
                head = tokens_text.replace(" ", "")
        if head:
            n_fields.append({"key": "tokens", "text": head, "priority": 80})
        if ch_text:
            ch_n = ("◈" + ch_text[2:]) if ch_text.startswith("CH") else ch_text
            n_fields.append({"key": "ch", "text": ch_n, "priority": 75})
        ctx_n = ""
        if ctx_text:
            try:
                pct = float(ctx_text.split("%")[0])
                icon = ("▂" if pct < 25 else ("▄" if pct < 50 else
                                            ("▆" if pct < 75 else "█")))
                ctx_n = "%s%.0f%%" % (icon, pct)
            except ValueError:
                ctx_n = ""
        ttft_n = (("⏱" + ttft_text[len("TTFT "):])
                  if ttft_text.startswith("TTFT ") else ttft_text)
        stat = " ".join(x for x in (ctx_n, ttft_n) if x)
        if stat:
            n_fields.append({"key": "stat", "text": stat, "priority": 110})
        model_n = model.replace("[1m]", "")
        if reasoning:
            model_n += " · " + _THINK_SHORT.get(reasoning, reasoning)
        if model_n:
            n_fields.append({"key": "model", "text": model_n, "priority": 100})
        if cost_text:
            n_fields.append({"key": "cost", "text": cost_text, "priority": 30})
        line2 = _fit_line(n_fields, line_cells, sep="|")
    else:
        badge = "codex" + (" · " + duration if duration else "")
        line1 = _fit_line([
            {"key": "cwd", "text": cwd_display, "priority": 90},
            {"key": "git", "text": git_text, "priority": 60},
            {"key": "herdr", "text": herdr, "priority": 40},
            {"key": "badge", "text": badge, "priority": 100, "required": True},
        ], line_cells)
        line2 = _fit_line([
            {"key": "tokens", "text": tokens_text, "priority": 80},
            {"key": "r", "text": r_text, "priority": 60},
            {"key": "ch", "text": ch_text, "priority": 75},
            {"key": "cp", "text": cp_text, "priority": 50},
            {"key": "ctx", "text": ctx_text, "priority": 85},
            {"key": "ttft", "text": ttft_text, "priority": 70},
            {"key": "model", "text": model_text, "priority": 100},
            {"key": "cost", "text": cost_text, "priority": 30},
        ], line_cells)
    return _enforce_limits(_build_tree(line1, line2))


def render_from_meta(meta, deadline):
    """Resolve the snapshot from params._meta, swallowing all data faults."""
    global _LAST_TREE
    if not isinstance(meta, dict):
        return _minimal_tree()
    state = meta.get(STATE_META_KEY)
    if state is None:
        return _minimal_tree()
    if not isinstance(state, dict):
        return _copy_tree(_LAST_TREE) if _LAST_TREE is not None else _minimal_tree()
    try:
        tree = _render_snapshot(state, deadline)
    except Exception:
        tree = None
    if tree is None:
        return _minimal_tree()
    _LAST_TREE = _copy_tree(tree)
    return tree


def respond(method, params):
    if method == "initialize":
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": {"name": SERVER_NAME, "version": "1.0"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call":
        if not isinstance(params, dict) or params.get("name") != TOOL["name"]:
            raise ValueError("Unknown tool name")
        return {
            "content": [
                {"type": "text", "text": "The statusline resource is %s." % URI}
            ]
        }
    if method == "resources/list":
        return {"resources": [RESOURCE]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        if not isinstance(params, dict) or params.get("uri") != URI:
            raise ValueError("Unknown resource URI")
        deadline = time.monotonic() + READ_BUDGET_S
        meta = params.get("_meta")
        try:
            tree = render_from_meta(meta, deadline)
        except Exception:
            tree = _minimal_tree()
        return {
            "contents": [
                {
                    "uri": URI,
                    "mimeType": "application/json",
                    "text": json.dumps(tree, ensure_ascii=False),
                }
            ]
        }
    raise KeyError(method)


# ---- stdin, signals and exit paths ----

def _block_signals():
    mask = getattr(signal, "pthread_sigmask", None)
    if mask is None:
        return
    sigs = set()
    for name in ("SIGTERM", "SIGHUP", "SIGINT"):
        sig = getattr(signal, name, None)
        if sig is not None:
            sigs.add(sig)
    try:
        mask(signal.SIG_BLOCK, sigs)
    except Exception:
        pass


def _on_signal(signum, frame):
    """Host signal: block re-entry, killpg the git tree, exit rc=0 silently."""
    _block_signals()
    _kill_git()
    os._exit(0)


def _silence_stdout():
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 1)
        os.close(devnull)
    except Exception:
        pass


def _exit_clean():
    _block_signals()
    _kill_git()
    os._exit(0)


_OVERLONG = object()


def _stdin_lines(limit):
    """Yield complete input lines (bytes) with memory bounded by limit+chunk.
    A line longer than limit yields the _OVERLONG sentinel and is discarded."""
    buf = bytearray()
    overlong = False
    stream = sys.stdin.buffer
    try:
        fd = stream.fileno()
    except Exception:
        fd = None
    while True:
        try:
            data = os.read(fd, 65536) if fd is not None else stream.read1(65536)
        except InterruptedError:
            continue
        except Exception:
            data = b""
        if not data:
            if overlong:
                yield _OVERLONG
            elif buf:
                yield bytes(buf)
            return
        start = 0
        while True:
            nl = data.find(b"\n", start)
            if nl < 0:
                chunk = data[start:]
                if not overlong:
                    if len(buf) + len(chunk) > limit:
                        overlong = True
                        buf = bytearray()
                    else:
                        buf.extend(chunk)
                break
            chunk = data[start:nl]
            if overlong:
                overlong = False
                buf = bytearray()
                yield _OVERLONG
            elif len(buf) + len(chunk) > limit:
                buf = bytearray()
                yield _OVERLONG
            else:
                buf.extend(chunk)
                yield bytes(buf)
                buf = bytearray()
            start = nl + 1


def main():
    out = getattr(sys.stdout, "buffer", sys.stdout)
    for item in _stdin_lines(MAX_STDIN_LINE):
        if item is _OVERLONG:
            reply = {"jsonrpc": "2.0", "id": None,
                     "error": {"code": -32600, "message": "Invalid request"}}
        else:
            reply = {"jsonrpc": "2.0", "id": None}
            try:
                request = json.loads(item.decode("utf-8"))
                if not isinstance(request, dict) or not isinstance(
                        request.get("method"), str):
                    reply["error"] = {"code": -32600, "message": "Invalid request"}
                elif "id" not in request:
                    continue
                else:
                    reply["id"] = request["id"]
                    reply["result"] = respond(request["method"],
                                              request.get("params", {}))
            except (json.JSONDecodeError, UnicodeDecodeError):
                reply["error"] = {"code": -32700, "message": "Parse error"}
            except KeyError:
                reply["error"] = {"code": -32601, "message": "Method not found"}
            except (TypeError, ValueError, AttributeError):
                reply["error"] = {"code": -32602, "message": "Invalid parameters"}
        data = json.dumps(reply, ensure_ascii=False).encode("utf-8") + b"\n"
        try:
            if hasattr(out, "write"):
                out.write(data)
                out.flush()
            else:
                sys.stdout.write(data.decode("utf-8"))
                sys.stdout.flush()
        except (BrokenPipeError, OSError, ValueError):
            _silence_stdout()
            return 0
    return 0


if __name__ == "__main__":
    for _sig_name in ("SIGTERM", "SIGHUP", "SIGINT"):
        _sig = getattr(signal, _sig_name, None)
        if _sig is None:
            continue
        try:
            signal.signal(_sig, _on_signal)
        except Exception:
            pass
    try:
        main()
    except BaseException:
        pass
    _exit_clean()
