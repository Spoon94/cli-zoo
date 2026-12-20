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
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
import unicodedata
from collections import OrderedDict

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

# Runtime resource limits.
READ_BUDGET_S = 1.5              # whole resources/read handling
GIT_TIMEOUT_S = 0.8              # single git status child
GIT_TTL_S = 7.0                  # per-cwd git result cache
REAP_TIMEOUT_S = 0.5             # wait after killpg
LRU_CAPACITY = 64                # thread and cwd state
MAX_STDIN_LINE = 8 * 1024 * 1024  # single JSON-RPC input line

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
_THREAD_STATE = None
_LAST_TREE = None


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
    if not cod:
        try:
            cod = os.path.join(os.path.expanduser("~"), ".codex")
        except Exception:
            cod = os.path.join(os.environ.get("HOME") or "/tmp", ".codex")
    return cod


_CODEX_HOME = _default_cache()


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
    if p is None or p.poll() is not None:
        return
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass
    try:
        p.communicate(timeout=REAP_TIMEOUT_S)
    except Exception:
        try:
            p.wait(timeout=0.2)
        except Exception:
            pass


def _git_child_setup(timeout):
    """Run in the forked child before exec: alarm(int(timeout)+1) expires git
    even if the parent is SIGKILLed. Any error must not block git start."""
    try:
        signal.alarm(max(1, int(timeout) + 1))
    except Exception:
        pass


def sh(args, timeout):
    """Run git in its own session; timeout/exception kills the whole tree and
    returns the _SH_FAILED sentinel so callers can tell it apart from a normal
    exit (including a fast non-repo exit with rc 128 and empty stdout)."""
    global _GIT
    p = None
    try:
        kwargs = {"start_new_session": True} if hasattr(os, "killpg") else {}
        kwargs["preexec_fn"] = lambda: _git_child_setup(timeout)
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, **kwargs)
        _GIT = p
        out, _ = p.communicate(timeout=timeout)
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


def _get_git(cwd, deadline):
    """7s per-cwd cache (LRU 64); respects the read deadline; skips if cwd is
    not a directory and reuses a stale cached value when budget is short."""
    global _GIT_CACHE
    if _GIT_CACHE is None:
        _GIT_CACHE = _LRU(LRU_CAPACITY)
    entry = _GIT_CACHE.get(cwd)
    now = time.monotonic()
    if entry is not None and now - entry[0] < GIT_TTL_S:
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


def _fit_line(fields, max_cells):
    """Join fields in display order within max_cells display cells. When over
    budget, the lowest-priority non-required field is clipped from its tail
    (removed if nothing fits) until the line fits."""
    fields = [dict(f) for f in fields if f.get("text")]
    sep_w = _dwidth(" | ")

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
    return " | ".join(f["text"] for f in fields)


def _herdr_text():
    raw = [os.environ.get("HERDR_WORKSPACE_ID") or "",
           os.environ.get("HERDR_TAB_ID") or "",
           os.environ.get("HERDR_PANE_ID") or ""]
    if not any(raw):
        return ""
    ws = _clip_utf8(_clean_text(raw[0]), MAX_FIELD_BYTES)
    tab = _clip_utf8(_clean_text(raw[1].split(":")[-1]) if raw[1] else "",
                     MAX_FIELD_BYTES)
    pane = _clip_utf8(_clean_text(raw[2].split(":")[-1]) if raw[2] else "",
                      MAX_FIELD_BYTES)
    return ":".join(p for p in (ws, tab, pane) if p)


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


def _ctx_text(usage):
    if not isinstance(usage, dict):
        return ""
    context = usage.get("context")
    if not isinstance(context, dict):
        return ""
    used = _num_float(context.get("used_tokens"))
    window = _num_float(context.get("context_window_size"))
    if used is None or window is None or window <= 0:
        return ""
    pct = min(100.0, max(0.0, used / window * 100.0))
    return "%.2f%%/%s" % (pct, fmt(window))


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
    workspace = thread.get("workspace")
    model_obj = thread.get("model")
    if not isinstance(workspace, dict) or not isinstance(model_obj, dict):
        return None
    raw_cwd = workspace.get("cwd")
    if not isinstance(raw_cwd, str):
        return None
    cwd_clean = _clean_text(raw_cwd)
    model = ""
    for key in ("display_name", "id", "provider"):
        model = _clean_text(model_obj.get(key))
        if model:
            break
    if not cwd_clean or not model:
        return None
    reasoning = _clean_text(model_obj.get("reasoning_level"))
    if not reasoning:
        reasoning = _clean_text(thread.get("reasoning_level"))

    cwd_display = _clip_utf8(_fold_home(cwd_clean), MAX_FIELD_BYTES)
    model = _clip_utf8(model, MAX_FIELD_BYTES)
    reasoning = _clip_utf8(reasoning, MAX_FIELD_BYTES)

    git_text = ""
    if raw_cwd:
        g = _get_git(raw_cwd, deadline)
        if g and g.get("text"):
            git_text = _clip_utf8(g["text"], MAX_FIELD_BYTES)
    herdr = _herdr_text()
    usage = thread.get("usage")
    tokens_text, r_text = _tokens_texts(usage)
    ctx_text = _ctx_text(usage)
    cost_text = _cost_text(usage)
    model_text = model + (" · " + reasoning if reasoning else "")

    line1 = _fit_line([
        {"key": "cwd", "text": cwd_display, "priority": 90},
        {"key": "git", "text": git_text, "priority": 60},
        {"key": "herdr", "text": herdr, "priority": 40},
        {"key": "badge", "text": "codex", "priority": 100, "required": True},
    ], LINE_MAX_CELLS)
    line2 = _fit_line([
        {"key": "tokens", "text": tokens_text, "priority": 80},
        {"key": "r", "text": r_text, "priority": 60},
        {"key": "ctx", "text": ctx_text, "priority": 75},
        {"key": "model", "text": model_text, "priority": 100},
        {"key": "cost", "text": cost_text, "priority": 30},
    ], LINE_MAX_CELLS)
    return _enforce_limits(_build_tree(line1, line2))


def render_from_meta(meta, deadline):
    """Resolve the snapshot from params._meta, swallowing all data faults."""
    global _LAST_TREE, _THREAD_STATE
    if _THREAD_STATE is None:
        _THREAD_STATE = _LRU(LRU_CAPACITY)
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
    thread = state.get("thread")
    if isinstance(thread, dict):
        tid = thread.get("id")
        if isinstance(tid, str) and tid:
            _THREAD_STATE.put(tid, _copy_tree(tree))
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
