#!/usr/bin/env python3
"""wren-codex MCP protocol and UI tree tests (C1).

Modes:
  --protocol  drive wren-codex.py over stdio: initialize/ping/tools/list/
              resources/list/resources/templates/list/resources/read, the one
              statusline entrypoint, missing _meta / bad snapshots, and the
              JSON-RPC error boundary (-32700/-32600/-32601/-32602)
  --ui        flatten the returned UI tree into lines and assert the two-row
              shape, home folding, maxLines=1 and every hard limit (64 KiB
              JSON, 16 KiB leaf text, 256 nodes, depth 16, no ANSI/control,
              allowed color names), including oversized synthetic snapshots
              that must be truncated instead of failing

Process guardrail: every payload child is started with
subprocess.Popen(..., start_new_session=True), stdin is closed in finally,
wait has a timeout, and a timeout kills the process group with os.killpg.
Each mode ends with a ps check for residual children and new zombies and
prints that evidence line. Fixtures are synthetic and use a temp HOME/CODEX_HOME.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import select
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAYLOAD = os.path.join(ROOT, "zoo-scripts", "wren", "wren-codex.py")

URI = "ui://wren-statusline/footer"
STATE_META_KEY = "com.openai/codex-statusline-state"
MAX_TREE_BYTES = 64 * 1024
MAX_LEAF_BYTES = 16 * 1024
MAX_NODES = 256
MAX_DEPTH = 16
LINE_MAX_CELLS = 120
ALLOWED_COLORS = frozenset((
    "primary", "surface", "accent",
    "black", "red", "green", "yellow", "blue", "magenta", "cyan", "white",
    "status-model", "status-path", "status-branch", "status-state",
    "status-usage", "status-limit", "status-metadata", "status-mode",
    "status-thread", "status-progress",
))
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
CTX_TOKEN_RE = re.compile(r"(?<!CH)(?<![0-9.])([0-9]+(?:\.[0-9]+)?)%(?:/[^ |]+)?")


def ps_rows():
    """Process table via ps (short-lived, not a payload child)."""
    r = subprocess.run(["ps", "-axww", "-o", "stat=,pid=,ppid=,args="],
                       capture_output=True, text=True, timeout=10)
    rows = []
    for line in r.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            try:
                pid, ppid = int(parts[1]), int(parts[2])
            except ValueError:
                continue
            rows.append({"stat": parts[0], "pid": pid,
                         "ppid": ppid, "args": parts[3]})
    return rows


def ps_pgid_rows():
    """Process table with process-group ids (for spawned-group evidence)."""
    r = subprocess.run(["ps", "-axo", "pgid=,stat=,pid=,args="],
                       capture_output=True, text=True, timeout=10)
    rows = []
    for line in r.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 3:
            continue
        try:
            pgid, pid = int(parts[0]), int(parts[2])
        except ValueError:
            continue
        rows.append({"pgid": pgid, "stat": parts[1], "pid": pid,
                     "args": parts[3] if len(parts) > 3 else ""})
    return rows


def zombie_pids(rows):
    return {row["pid"] for row in rows if row["stat"].startswith("Z")}


class Guard:
    """Owns payload children and checks ps evidence after a mode finishes."""

    def __init__(self, marker):
        self.marker = marker
        self.baseline = zombie_pids(ps_rows())
        self.children = []
        self.pgids = set()

    def spawn(self, argv, env, cwd=None):
        kwargs = {}
        if cwd is not None:
            kwargs["cwd"] = cwd
        p = subprocess.Popen(argv, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=env, start_new_session=True, **kwargs)
        self.children.append(p)
        self.pgids.add(p.pid)
        return p

    def cleanup_proc(self, p, timeout=5.0):
        timed_out = False
        try:
            if p.stdin is not None:
                p.stdin.close()
        except Exception:
            pass
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(os.getpgid(p.pid), signal.SIGKILL)
            except Exception:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except Exception:
                    try:
                        p.kill()
                    except Exception:
                        pass
            try:
                p.wait(timeout=timeout)
            except Exception:
                pass
        return timed_out

    def evidence(self):
        time.sleep(0.3)
        rows = ps_rows()
        marker_rows = [r for r in rows
                       if self.marker in r["args"] and "ps -axww" not in r["args"]]
        after_z = zombie_pids(rows)
        # Only zombies attributable to this run count: direct children of the
        # test process or orphans reparented to init (ppid 1). The host has
        # unrelated transient zombies under long-lived GUI processes.
        me = os.getpid()
        new_z = sorted(r["pid"] for r in rows
                       if r["stat"].startswith("Z")
                       and r["pid"] not in self.baseline
                       and r["ppid"] in (1, me))
        pgid_rows = [r for r in ps_pgid_rows()
                     if r["pgid"] in self.pgids and r["pid"] != me]
        pgid_z = [r["pid"] for r in pgid_rows if r["stat"].startswith("Z")]
        alive = [p.pid for p in self.children if p.poll() is None]
        ok = not marker_rows and not new_z and not alive and not pgid_rows
        print("EVIDENCE: residual child processes=%d (marker=%s); "
              "pgid processes=%d (groups=%d, pgid zombies=%d); "
              "new zombies=%d (baseline zombies=%d, after=%d)"
              % (len(marker_rows), self.marker, len(pgid_rows),
                 len(self.pgids), len(pgid_z), len(new_z),
                 len(self.baseline), len(after_z)))
        if new_z:
            print("EVIDENCE-DETAIL: new zombie pids=%s" % new_z)
        if marker_rows:
            print("EVIDENCE-DETAIL: residual pids=%s"
                  % [r["pid"] for r in marker_rows])
        if pgid_rows:
            print("EVIDENCE-DETAIL: pgid residual pids=%s"
                  % [(r["pid"], r["pgid"], r["stat"]) for r in pgid_rows])
        return ok


class Client:
    """Line-delimited JSON-RPC client over the payload's stdio."""

    def __init__(self, guard, script, env):
        self.guard = guard
        self.p = guard.spawn([sys.executable, script], env)
        self.fd = self.p.stdout.fileno()
        self.buf = b""
        self.finished = None

    def send_raw(self, data):
        self.p.stdin.write(data)
        self.p.stdin.flush()

    def send_obj(self, obj):
        self.send_raw((json.dumps(obj) + "\n").encode("utf-8"))

    def read_line(self, timeout=5.0):
        deadline = time.time() + timeout
        while b"\n" not in self.buf:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise TimeoutError("no reply within %.2fs" % timeout)
            ready, _, _ = select.select([self.fd], [], [], remaining)
            if not ready:
                raise TimeoutError("no reply within %.2fs" % timeout)
            chunk = os.read(self.fd, 65536)
            if not chunk:
                raise EOFError("stdout closed")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return json.loads(line.decode("utf-8"))

    def request(self, obj, timeout=5.0):
        self.send_obj(obj)
        return self.read_line(timeout)

    def finish(self, timeout=5.0):
        if self.finished is not None:
            return self.finished
        timed_out = self.guard.cleanup_proc(self.p, timeout)
        extra = self.buf
        try:
            while True:
                chunk = os.read(self.fd, 65536)
                if not chunk:
                    break
                extra += chunk
        except OSError:
            pass
        err = b""
        try:
            err = self.p.stderr.read() or b""
        except Exception:
            pass
        rc = self.p.returncode
        for fh in (self.p.stdin, self.p.stdout, self.p.stderr):
            try:
                fh.close()
            except Exception:
                pass
        self.finished = {"timed_out": timed_out, "rc": rc,
                         "extra": extra, "stderr": err}
        return self.finished


def snapshot(cwd, model, reasoning=None, usage=None, thread_id=None):
    m = {"display_name": model}
    if reasoning is not None:
        m["reasoning_level"] = reasoning
    thread = {"workspace": {"cwd": cwd}, "model": m}
    if thread_id is not None:
        thread["id"] = thread_id
    if usage is not None:
        thread["usage"] = usage
    return {"thread": thread}


def flatten_tree(tree):
    """Validate the fixed two-row shape and return the two flat line strings."""
    assert isinstance(tree, dict), "tree is not an object"
    assert tree.get("type") == "col", "root is not col"
    assert tree.get("props", {}).get("gap") == 0, "root gap != 0"
    rows = tree.get("children")
    assert isinstance(rows, list) and len(rows) == 2, "root must have 2 rows"
    lines = []
    for row in rows:
        assert isinstance(row, dict) and row.get("type") == "row", "child not row"
        props = row.get("props", {})
        assert props.get("gap") == 0 and props.get("wrap") == "nowrap", \
            "row props must be gap=0, wrap=nowrap"
        parts = []
        for child in row.get("children", []):
            assert child.get("type") == "text", "row child not text"
            assert child.get("props", {}).get("maxLines") == 1, \
                "text maxLines != 1"
            texts = child.get("children")
            assert isinstance(texts, list), "text children not a list"
            for t in texts:
                assert isinstance(t, str), "text child not a string"
            parts.append("".join(texts))
        lines.append(" ".join(parts))
    return lines


def check_limits(tree, text):
    """Assert every hard limit and the text/color rules on a returned tree."""
    encoded = text.encode("utf-8")
    assert len(encoded) <= MAX_TREE_BYTES, \
        "tree JSON %d > %d" % (len(encoded), MAX_TREE_BYTES)
    nodes = 0
    max_depth = 0
    strings = []
    colors = []

    def walk(cur, depth):
        nonlocal nodes, max_depth
        if cur is None:
            return
        nodes += 1
        if depth > max_depth:
            max_depth = depth
        if isinstance(cur, str):
            strings.append(cur)
        elif isinstance(cur, dict):
            props = cur.get("props")
            if isinstance(props, dict):
                for key in ("color", "background"):
                    if key in props and props[key] is not None:
                        colors.append(props[key])
            for val in cur.values():
                walk(val, depth + 1)
        elif isinstance(cur, list):
            for val in cur:
                walk(val, depth + 1)

    walk(tree, 0)
    assert nodes <= MAX_NODES, "nodes %d > %d" % (nodes, MAX_NODES)
    assert max_depth <= MAX_DEPTH, "depth %d > %d" % (max_depth, MAX_DEPTH)
    leaf_bytes = sum(len(s.encode("utf-8")) for s in strings)
    assert leaf_bytes <= MAX_LEAF_BYTES, \
        "leaf text %d > %d" % (leaf_bytes, MAX_LEAF_BYTES)
    for s in strings:
        assert "\x1b" not in s, "ESC leaked into tree text"
        for ch in s:
            o = ord(ch)
            assert o >= 0x20 and not (0x7f <= o <= 0x9f), \
                "control char U+%04X in tree text" % o
            assert ch not in "\r\n\t\u2028\u2029", \
                "line break not flattened in tree text"
    for color in colors:
        assert color in ALLOWED_COLORS or HEX_COLOR_RE.match(color or ""), \
            "disallowed color %r" % (color,)


def dwidth(s):
    w = 0
    for ch in s:
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def tag_rows(tag):
    return [r for r in ps_rows() if tag in r["args"] and "ps -axww" not in r["args"]]


def assert_tag_gone(tag, timeout=1.5, label=""):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not tag_rows(tag):
            return
        time.sleep(0.05)
    survivors = tag_rows(tag)
    for row in survivors:
        try:
            os.kill(row["pid"], signal.SIGKILL)
        except Exception:
            try:
                os.killpg(row["pid"], signal.SIGKILL)
            except Exception:
                pass
    raise AssertionError("orphan survived %s: tag=%s pids=%s"
                         % (label, tag, [r["pid"] for r in survivors]))


def rss_kb(pid):
    r = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)],
                       capture_output=True, text=True, timeout=10)
    try:
        return int(r.stdout.strip())
    except ValueError:
        return -1


def read_result(req_id, params):
    return {"jsonrpc": "2.0", "id": req_id, "method": "resources/read",
            "params": params}


def tree_from_reply(reply, label=""):
    assert "error" not in reply, "%s returned error: %r" % (label, reply)
    assert reply.get("id") is not None
    contents = reply["result"]["contents"]
    assert isinstance(contents, list) and len(contents) == 1, \
        "contents must have exactly one entry"
    entry = contents[0]
    assert entry["uri"] == URI and entry["mimeType"] == "application/json"
    text = entry["text"]
    assert isinstance(text, str)
    tree = json.loads(text)
    lines = flatten_tree(tree)
    check_limits(tree, text)
    for ln in lines:
        assert dwidth(ln) <= LINE_MAX_CELLS, \
            "%s line wider than %d cells: %d" % (label, LINE_MAX_CELLS,
                                                 dwidth(ln))
    return tree, lines, text


def test_protocol(client, home):
    # initialize
    r = client.request({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2025-06-18",
                                   "capabilities": {},
                                   "clientInfo": {"name": "t", "version": "1"}}})
    assert r.get("jsonrpc") == "2.0" and r.get("id") == 1
    assert "error" not in r and "result" in r
    res = r["result"]
    assert res["protocolVersion"] == "2025-06-18"
    assert "tools" in res["capabilities"] and "resources" in res["capabilities"]
    assert res["serverInfo"]["name"] == "wren-statusline"

    # notification without id must not get a reply
    client.send_obj({"jsonrpc": "2.0", "method": "notifications/initialized"})
    try:
        extra = client.read_line(timeout=0.35)
        raise AssertionError("notification got a reply: %r" % extra)
    except TimeoutError:
        pass

    # ping
    r = client.request({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert r.get("id") == 2 and r.get("result") == {} and "error" not in r

    # tools/list: exactly one statusline entrypoint
    r = client.request({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    tools = r["result"]["tools"]
    assert isinstance(tools, list) and len(tools) == 1, "must list one tool"
    tool = tools[0]
    assert tool["name"] == "statusline"
    eps = tool["_meta"]["openai/ui"]["entrypoints"]
    assert eps == [{"type": "statusline", "resourceUri": URI}], \
        "bad entrypoints: %r" % (eps,)
    assert tool.get("inputSchema", {}).get("type") == "object"

    # tools/call for the advertised tool
    r = client.request({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                        "params": {"name": "statusline"}})
    assert "error" not in r and r["result"]["content"]
    assert r["result"]["content"][0]["type"] == "text"

    # resources/list: exactly one resource at the advertised URI
    r = client.request({"jsonrpc": "2.0", "id": 5, "method": "resources/list"})
    resources = r["result"]["resources"]
    assert isinstance(resources, list) and len(resources) == 1
    assert resources[0]["uri"] == URI
    assert resources[0]["mimeType"] == "application/json"

    # resources/templates/list
    r = client.request({"jsonrpc": "2.0", "id": 6,
                        "method": "resources/templates/list"})
    assert r["result"] == {"resourceTemplates": []}

    # resources/read with a valid synthetic snapshot
    snap = snapshot(os.path.join(home, "project", "demo"), "Test Model", "high")
    r = client.request(read_result(7, {"uri": URI,
                                       "_meta": {STATE_META_KEY: snap}}))
    _tree, lines, _text = tree_from_reply(r, "valid snapshot")
    assert "~/project/demo" in lines[0] and "codex" in lines[0]
    assert "Test Model" in lines[1] and "high" in lines[1]

    # missing _meta -> minimal two-line tree
    r = client.request(read_result(8, {"uri": URI}))
    _tree, lines, _text = tree_from_reply(r, "missing meta")
    assert lines == ["?", "codex"], "minimal tree mismatch: %r" % (lines,)

    # bad snapshots (non-object / wrong field types) stay valid trees
    bad_states = [
        "not-an-object",
        [1, 2, 3],
        42,
        {"thread": "nope"},
        {"thread": {"workspace": {"cwd": 123},
                    "model": {"display_name": []}}},
        {"thread": {"workspace": {}, "model": {}}},
    ]
    req_id = 9
    for state in bad_states:
        r = client.request(read_result(req_id, {
            "uri": URI, "_meta": {STATE_META_KEY: state}}))
        _tree, lines, _text = tree_from_reply(r, "bad snapshot %r" % (state,))
        assert len(lines) == 2 and all(isinstance(x, str) for x in lines)
        req_id += 1

    # parse error
    client.send_raw(b"{not json\n")
    r = client.read_line()
    assert r.get("error", {}).get("code") == -32700, "expected -32700: %r" % r
    assert r.get("id") is None

    # invalid request (not an object / missing method)
    client.send_raw(b"[]\n")
    r = client.read_line()
    assert r.get("error", {}).get("code") == -32600, "expected -32600: %r" % r
    client.send_raw(b'{"jsonrpc":"2.0"}\n')
    r = client.read_line()
    assert r.get("error", {}).get("code") == -32600, "expected -32600: %r" % r

    # unknown method
    r = client.request({"jsonrpc": "2.0", "id": 30, "method": "no/such"})
    assert r.get("id") == 30
    assert r.get("error", {}).get("code") == -32601, "expected -32601: %r" % r

    # invalid resource URI
    r = client.request(read_result(31, {"uri": "ui://other/footer"}))
    assert r.get("error", {}).get("code") == -32602, "expected -32602: %r" % r

    # unknown tool and bad params shape
    r = client.request({"jsonrpc": "2.0", "id": 32, "method": "tools/call",
                        "params": {"name": "not-statusline"}})
    assert r.get("error", {}).get("code") == -32602, "expected -32602: %r" % r
    r = client.request({"jsonrpc": "2.0", "id": 33, "method": "resources/read",
                        "params": []})
    assert r.get("error", {}).get("code") == -32602, "expected -32602: %r" % r


def test_ui(client, home):
    # normal synthetic snapshot: home folded, model and reasoning present
    snap = snapshot(os.path.join(home, "project", "demo"), "Test Model", "high")
    r = client.request(read_result(1, {"uri": URI,
                                       "_meta": {STATE_META_KEY: snap}}))
    tree, lines, text = tree_from_reply(r, "normal")
    assert lines[0] == "~/project/demo | codex", "line1=%r" % (lines[0],)
    assert "Test Model" in lines[1] and "high" in lines[1]
    assert " · " in lines[1]

    # without reasoning, line2 is just the model
    snap2 = snapshot(os.path.join(home, "work"), "Solo Model")
    r = client.request(read_result(2, {"uri": URI,
                                       "_meta": {STATE_META_KEY: snap2}}))
    _tree, lines2, _text = tree_from_reply(r, "no reasoning")
    assert lines2[0] == "~/work | codex"
    assert lines2[1] == "Solo Model", "line2=%r" % (lines2[1],)

    # oversized ASCII snapshot with ANSI, newline and tab: must be truncated,
    # not turned into an error
    huge_cwd = os.path.join(home, "\x1b[31m" + "A" * 70000 + "\nsecond")
    huge_model = "M" * 70000 + "\x1b[0m"
    huge_reason = "\t" + "R" * 70000
    r = client.request(read_result(3, {
        "uri": URI,
        "_meta": {STATE_META_KEY: snapshot(huge_cwd, huge_model, huge_reason)}}))
    _tree, lines3, text3 = tree_from_reply(r, "huge ascii")
    assert lines3[0].startswith("~/"), "folded huge cwd lost ~: %r" % lines3[0][:20]
    assert "codex" in lines3[0]
    assert "A" * 5000 not in lines3[0], "oversized cwd was not truncated"
    assert "M" * 5000 not in lines3[1], "oversized model was not truncated"
    assert len(text3.encode("utf-8")) <= MAX_TREE_BYTES

    # oversized CJK snapshot: truncation must stay valid UTF-8
    cjk_cwd = os.path.join(home, "目录" * 8000)
    cjk_model = "模型" * 8000
    cjk_reason = "思考" * 8000
    r = client.request(read_result(4, {
        "uri": URI,
        "_meta": {STATE_META_KEY: snapshot(cjk_cwd, cjk_model, cjk_reason)}}))
    _tree, lines4, _text = tree_from_reply(r, "huge cjk")
    assert lines4[0].startswith("~/")
    assert "codex" in lines4[0]
    assert "模型" in lines4[1]

    # missing fields -> minimal tree with the same shape and limits
    r = client.request(read_result(5, {
        "uri": URI, "_meta": {STATE_META_KEY: {"thread": {}}}}))
    _tree, lines5, _text = tree_from_reply(r, "missing fields")
    assert lines5 == ["?", "codex"]




def _iso(epoch=None):
    if epoch is None:
        epoch = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def U(inp, cached=0, cw=0, out=0):
    return {"input_tokens": inp, "cached_input_tokens": cached,
            "cache_write_input_tokens": cw, "output_tokens": out,
            "reasoning_output_tokens": 0, "total_tokens": inp + out}


def ev_session(tid, ts=None):
    t = _iso(ts)
    return {"timestamp": t, "ordinal": 0, "type": "session_meta",
            "payload": {"id": tid, "session_id": tid, "timestamp": t,
                        "cwd": "/tmp"}}


def ev_tc(last, total=None, window=None, ordinal=0):
    info = {"last_token_usage": last}
    if total is not None:
        info["total_token_usage"] = total
    if window is not None:
        info["model_context_window"] = window
    return {"timestamp": "2026-01-01T00:00:00Z", "ordinal": ordinal,
            "type": "event_msg",
            "payload": {"type": "token_count", "info": info}}


def ev_tur(usage, thread_total=None, turn_total=None, ordinal=0):
    payload = {"usage": usage}
    if thread_total is not None:
        payload["thread_token_usage"] = thread_total
    if turn_total is not None:
        payload["turn_token_usage"] = turn_total
    return {"timestamp": "2026-01-01T00:00:00Z", "ordinal": ordinal,
            "type": "token_usage_record", "payload": payload}


def ev_task_started(window, ordinal=0):
    return {"timestamp": "2026-01-01T00:00:00Z", "ordinal": ordinal,
            "type": "event_msg",
            "payload": {"type": "task_started",
                        "model_context_window": window}}


def ev_task_complete(ms, ordinal=0):
    return {"timestamp": "2026-01-01T00:00:00Z", "ordinal": ordinal,
            "type": "event_msg",
            "payload": {"type": "task_complete",
                        "time_to_first_token_ms": ms}}


def ev_compacted(payload=None, ordinal=0):
    return {"timestamp": "2026-01-01T00:00:00Z", "ordinal": ordinal,
            "type": "compacted", "payload": payload or {"message": "summary"}}


def write_ev(path, events):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for ev in events:
            fh.write(json.dumps(ev, ensure_ascii=False) + "\n")


def rollout_file(codex_home, tid):
    return os.path.join(codex_home, "sessions", "2026", "01", "01",
                        "rollout-2026-01-01T00-00-00-%s.jsonl" % tid)


def write_state_db(codex_home, rows):
    os.makedirs(codex_home, exist_ok=True)
    db = os.path.join(codex_home, "state_5.sqlite")
    con = sqlite3.connect(db)
    try:
        con.execute(
            "CREATE TABLE IF NOT EXISTS threads ("
            "id TEXT, rollout_path TEXT, cwd TEXT, model TEXT, "
            "reasoning_effort TEXT, created_at_ms INTEGER, "
            "updated_at_ms INTEGER)")
        con.execute("DELETE FROM threads")
        for r in rows:
            con.execute(
                "INSERT INTO threads (id, rollout_path, cwd, model, "
                "reasoning_effort, created_at_ms, updated_at_ms) "
                "VALUES (?,?,?,?,?,?,?)",
                (r.get("id"), r.get("rollout_path"), r.get("cwd", "/tmp"),
                 r.get("model", "Model"), r.get("reasoning_effort", ""),
                 r.get("created_at_ms", 0), r.get("created_at_ms", 0)))
        con.commit()
    finally:
        con.close()


def line2_ctx_token(line2):
    for m in CTX_TOKEN_RE.finditer(line2):
        if m.start() >= 2 and line2[m.start() - 2:m.start()] == "CH":
            continue
        return m.group(0)
    return None



def _start_sqlite_lock_holder(db):
    code = ("import sqlite3, sys\n"
            "con = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
            "con.execute('BEGIN EXCLUSIVE')\n"
            "print('locked', flush=True)\n"
            "sys.stdin.read()\n")
    p = subprocess.Popen([sys.executable, "-c", code, db],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True,
                         start_new_session=True)
    line = p.stdout.readline()
    if line.strip() != "locked":
        _stop_sqlite_holder(p)
        raise AssertionError("sqlite lock holder failed: %r"
                             % (line + p.stderr.read()[:200],))
    return p


def _stop_sqlite_holder(p):
    try:
        if p.stdin is not None:
            p.stdin.close()
    except Exception:
        pass
    try:
        p.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(p.pid), signal.SIGKILL)
        except Exception:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        try:
            p.wait(timeout=3.0)
        except Exception:
            pass
    for fh in (p.stdin, p.stdout, p.stderr):
        try:
            if fh is not None:
                fh.close()
        except Exception:
            pass


def _mk_sqlite(path, stmts, params=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    try:
        for i, st in enumerate(stmts):
            prm = params[i] if params else None
            if prm is None:
                con.execute(st)
            else:
                con.execute(st, prm)
        con.commit()
    finally:
        con.close()


def test_metrics(spawn, base_env, home, tmp, script):
    nogit = os.path.join(tmp, "nogit")
    ch = os.path.join(tmp, "codex-main")
    os.makedirs(ch, exist_ok=True)
    env = dict(base_env)
    env["CODEX_HOME"] = ch
    cl = spawn(env)
    rid = 1

    def rd(cli, tid, usage=None, cwd=None, model="Model"):
        nonlocal rid
        st = snapshot(cwd or nogit, model, usage=usage, thread_id=tid)
        _t, lines, _x = tree_from_reply(cli.request(read_result(
            rid, {"uri": URI, "_meta": {STATE_META_KEY: st}})), "metrics")
        rid += 1
        return lines

    # 1) latest valid request CH; token_count cumulative fallback for tokens
    t = "t-ch"
    write_ev(rollout_file(ch, t), [
        ev_tc(U(1000, 500, 0, 10), U(1000, 500, 0, 10), ordinal=1),
        ev_tc(U(2000, 1800, 0, 20), U(3000, 2300, 0, 30), ordinal=2),
    ])
    l1, l2 = rd(cl, t)
    assert "CH90.00%" in l2, l2
    assert "R2K" in l2, "rollout cumulative tokens missing: %r" % l2
    assert l1.endswith(" | codex"), l1

    # snapshot usage.total takes priority over rollout cumulative tokens
    snap_usage = {"total": {"total_input_tokens": 5000,
                            "cache_read_input_tokens": 1000,
                            "cache_write_input_tokens": 0,
                            "output_tokens": 50,
                            "other_input_tokens": 4000}}
    l1, l2 = rd(cl, t, usage=snap_usage)
    assert "CH90.00%" in l2, l2
    assert "R1K" in l2 and "R2K" not in l2, l2
    assert "↑4K ↓50" in l2, l2

    # 2) cached == 0 with session cache activity -> CH0.00%
    t = "t-cr0"
    write_ev(rollout_file(ch, t), [
        ev_tc(U(1000, 900, 0, 10), U(1000, 900, 0, 10), ordinal=1),
        ev_tc(U(500, 0, 0, 5), U(1500, 900, 0, 15), ordinal=2),
    ])
    _l1, l2 = rd(cl, t)
    assert "CH0.00%" in l2, l2

    # 3) session never had cache activity -> CH hidden
    t = "t-nocache"
    write_ev(rollout_file(ch, t), [
        ev_tc(U(1000, 0, 0, 10), U(1000, 0, 0, 10), ordinal=1)])
    _l1, l2 = rd(cl, t)
    assert "CH" not in l2 and "CP" not in l2 and "TTFT" not in l2, l2
    assert line2_ctx_token(l2) is None, "ctx should be hidden: %r" % l2

    # 4) invalid requests skipped (input 0, cached > input)
    t = "t-invalid"
    write_ev(rollout_file(ch, t), [
        ev_tc(U(1000, 900, 0, 10), U(1000, 900, 0, 10), ordinal=1),
        ev_tc(U(0, 0, 0, 0), U(1000, 900, 0, 10), ordinal=2),
        ev_tur(U(100, 200, 0, 5), U(1100, 1100, 0, 15), ordinal=3),
    ])
    _l1, l2 = rd(cl, t)
    assert "CH90.00%" in l2, l2

    # 5) token_count + token_usage_record for the same request are not summed
    t = "t-both"
    write_ev(rollout_file(ch, t), [
        ev_tc(U(1000, 400, 0, 10), U(1000, 400, 0, 10), ordinal=1),
        ev_tur(U(1000, 400, 0, 10), U(1000, 400, 0, 10), ordinal=2),
    ])
    _l1, l2 = rd(cl, t)
    assert "CH40.00%" in l2, l2
    assert "R400" in l2 and "R800" not in l2, l2

    # 6) ctx levels and window priority
    t = "t-ctx-req"
    write_ev(rollout_file(ch, t), [
        ev_tc(U(50000, 10000, 0, 10), U(50000, 10000, 0, 10),
              window=200000, ordinal=1)])
    snap_ctx = {"context": {"used_tokens": 90000,
                            "context_window_size": 1000000}}
    _l1, l2 = rd(cl, t, usage=snap_ctx)
    assert line2_ctx_token(l2) == "25.00%/200K", l2

    t = "t-ctx-ts"
    write_ev(rollout_file(ch, t), [
        ev_task_started(200000, ordinal=1),
        ev_tc(U(50000, 0, 0, 10), U(50000, 0, 0, 10), ordinal=2)])
    _l1, l2 = rd(cl, t, usage={"context": {"context_window_size": 1000000}})
    assert line2_ctx_token(l2) == "25.00%/200K", l2

    t = "t-ctx-post"
    write_ev(rollout_file(ch, t), [
        ev_task_started(1000000, ordinal=1),
        ev_compacted({"compactMetadata": {"postTokens": 284200}}, ordinal=2)])
    _l1, l2 = rd(cl, t)
    assert line2_ctx_token(l2) == "28.42%/1M", l2
    assert "CP1" in l2, l2

    t = "t-ctx-snap"
    _l1, l2 = rd(cl, t, usage={"context": {
        "used_tokens": 50000, "context_window_size": 200000}})
    assert line2_ctx_token(l2) == "25.00%/200K", l2

    t = "t-ctx-pct"
    _l1, l2 = rd(cl, t, usage={"context": {
        "used_percentage": 23.5, "context_window_size": 1000000}})
    assert line2_ctx_token(l2) == "23.50%/1M", l2

    t = "t-ctx-nowin"
    write_ev(rollout_file(ch, t), [
        ev_tc(U(50000, 0, 0, 10), U(50000, 0, 0, 10), ordinal=1)])
    _l1, l2 = rd(cl, t)
    assert line2_ctx_token(l2) is None, "ctx shown without window: %r" % l2

    # 7) compaction count
    t = "t-cp"
    write_ev(rollout_file(ch, t), [
        ev_compacted(ordinal=1),
        ev_compacted({"message": "second"}, ordinal=2)])
    _l1, l2 = rd(cl, t)
    assert "CP2" in l2, l2

    # 8) TTFT: latest task_complete persists while the next turn is active;
    #    switching threads clears it
    t = "t-ttft"
    write_ev(rollout_file(ch, t), [
        ev_task_started(200000, ordinal=1),
        ev_task_complete(6600, ordinal=2),
        ev_task_started(200000, ordinal=3)])
    _l1, l2 = rd(cl, t)
    assert "TTFT 6.6s" in l2, l2
    tb = "t-ttft-b"
    write_ev(rollout_file(ch, tb), [
        ev_task_started(200000, ordinal=1),
        ev_tc(U(1000, 500, 0, 10), U(1000, 500, 0, 10), ordinal=2)])
    _l1, l2 = rd(cl, tb)
    assert "TTFT" not in l2, "TTFT leaked across threads: %r" % l2
    t2 = "t-ttft2"
    write_ev(rollout_file(ch, t2), [
        ev_task_complete(6600, ordinal=1),
        ev_task_complete(12000, ordinal=2)])
    _l1, l2 = rd(cl, t2)
    assert "TTFT 12s" in l2, l2

    # 9) duration: sqlite created_at_ms preferred; future -> hidden;
    #    rollout session_meta timestamp fallback
    now = time.time()
    t_dur = "t-dur-db"
    roll_dur = rollout_file(ch, t_dur)
    write_ev(roll_dur, [])
    write_state_db(ch, [
        {"id": t_dur, "rollout_path": roll_dur,
         "created_at_ms": int((now - 125) * 1000)},
        {"id": "t-dur-future", "rollout_path": rollout_file(ch, "t-dur-future"),
         "created_at_ms": int((now + 3600) * 1000)},
    ])
    write_ev(rollout_file(ch, "t-dur-future"), [])
    l1, _l2 = rd(cl, t_dur)
    assert "codex · 2m" in l1, l1
    l1, _l2 = rd(cl, "t-dur-future")
    assert l1.endswith(" | codex") and "codex ·" not in l1, l1
    t_roll = "t-dur-roll"
    write_ev(rollout_file(ch, t_roll), [
        ev_session(t_roll, ts=now - 125)])
    l1, _l2 = rd(cl, t_roll)
    assert "codex · 2m" in l1, l1

    # 10) compaction scans converge over multiple 0.25s slices
    t_conv = "t-conv"
    path = rollout_file(ch, t_conv)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pad = "x" * 200
    with open(path, "w", encoding="utf-8") as fh:
        for i in range(80000):
            fh.write('{"timestamp":"2026-01-01T00:00:00Z","ordinal":%d,'
                     '"type":"response_item","payload":{"type":"message",'
                     '"content":"%s"}}\n' % (i, pad))
        fh.write(json.dumps(ev_tc(U(1000, 500, 0, 10),
                                  U(1000, 500, 0, 10), ordinal=80001)) + "\n")
        fh.write(json.dumps(ev_task_complete(6600, ordinal=80002)) + "\n")
    _l1, l2 = rd(cl, t_conv)
    assert "CH50.00%" not in l2, "first slice unexpectedly reached EOF: %r" % l2
    frames = 1
    while "CH50.00%" not in l2 and frames < 80:
        _l1, l2 = rd(cl, t_conv)
        frames += 1
    assert "CH50.00%" in l2 and "TTFT 6.6s" in l2, \
        "rollout did not converge in %d slices: %r" % (frames, l2)
    assert frames >= 2, "expected multi-slice convergence, got %d" % frames

    # 11) truncated rollout resets state
    t_tr = "t-trunc"
    p_tr = rollout_file(ch, t_tr)
    write_ev(p_tr, [ev_tc(U(1000, 900, 0, 10), U(1000, 900, 0, 10),
                          ordinal=1)] +
             [{"timestamp": "2026-01-01T00:00:00Z", "ordinal": i + 2,
               "type": "response_item", "payload": {"type": "message",
                                                    "content": "filler" * 20}}
              for i in range(80)])
    _l1, l2 = rd(cl, t_tr)
    assert "CH90.00%" in l2, l2
    write_ev(p_tr, [ev_tc(U(1000, 100, 0, 10), U(1000, 100, 0, 10),
                          ordinal=1)])
    _l1, l2 = rd(cl, t_tr)
    assert "CH10.00%" in l2 and "CH90.00%" not in l2, l2

    # 12) single line over 8 MiB is skipped whole; following records parsed
    t_gi = "t-giant"
    p_gi = rollout_file(ch, t_gi)
    os.makedirs(os.path.dirname(p_gi), exist_ok=True)
    with open(p_gi, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(ev_tc(U(1000, 900, 0, 10),
                                  U(1000, 900, 0, 10), ordinal=1)) + "\n")
        fh.write('{"type":"response_item","payload":{"blob":"')
        for _ in range(9):
            fh.write("x" * (1024 * 1024))
        fh.write('"}}\n')
        fh.write(json.dumps(ev_tc(U(1000, 250, 0, 10),
                                  U(2000, 1150, 0, 20), ordinal=3)) + "\n")
    _l1, l2 = rd(cl, t_gi)
    frames = 1
    while "CH25.00%" not in l2 and frames < 30:
        _l1, l2 = rd(cl, t_gi)
        frames += 1
    assert "CH25.00%" in l2, "giant line blocked later records: %r" % l2
    assert "R1K" in l2, l2

    # 13) sqlite corrupt -> bounded sessions scan; sqlite path change resets
    ch_bad = os.path.join(tmp, "codex-corrupt")
    t_bad = "t-sqlbad"
    write_ev(rollout_file(ch_bad, t_bad), [
        ev_tc(U(1000, 400, 0, 10), U(1000, 400, 0, 10), ordinal=1)])
    os.makedirs(ch_bad, exist_ok=True)
    with open(os.path.join(ch_bad, "state_5.sqlite"), "wb") as fh:
        fh.write(b"not a sqlite database")
    env_bad = dict(base_env)
    env_bad["CODEX_HOME"] = ch_bad
    cb = spawn(env_bad)
    _l1, l2 = rd(cb, t_bad)
    assert "CH40.00%" in l2, "sessions fallback failed: %r" % l2

    ch_db = os.path.join(tmp, "codex-db")
    os.makedirs(ch_db, exist_ok=True)
    t_db = "t-db"
    ra = os.path.join(ch_db, "custom", "rollout-a.jsonl")
    rb = os.path.join(ch_db, "custom", "rollout-b.jsonl")
    write_ev(ra, [ev_tc(U(1000, 800, 0, 10), U(1000, 800, 0, 10),
                        ordinal=1)])
    write_ev(rb, [ev_tc(U(1000, 300, 0, 10), U(1000, 300, 0, 10),
                        ordinal=1)])
    write_ev(rollout_file(ch_db, t_db), [
        ev_tc(U(1000, 200, 0, 10), U(1000, 200, 0, 10), ordinal=1)])
    write_state_db(ch_db, [{"id": t_db, "rollout_path": ra,
                            "created_at_ms": int((now - 125) * 1000)}])
    env_db = dict(base_env)
    env_db["CODEX_HOME"] = ch_db
    cd = spawn(env_db)
    l1, l2 = rd(cd, t_db)
    assert "CH80.00%" in l2, "sqlite rollout_path not preferred: %r" % l2
    write_state_db(ch_db, [{"id": t_db, "rollout_path": rb,
                            "created_at_ms": int((now - 125) * 1000)}])
    l1, l2 = rd(cd, t_db)
    assert "CH30.00%" in l2 and "CH80.00%" not in l2, \
        "rollout path change did not reset state: %r" % l2

    # 14) CODEX_HOME anchoring: decoy under HOME/.codex is ignored
    home2 = os.path.join(tmp, "home2")
    decoy_home = os.path.join(home2, ".codex")
    t_anchor = "t-anchor"
    write_ev(rollout_file(decoy_home, t_anchor), [
        ev_tc(U(1000, 990, 0, 10), U(1000, 990, 0, 10), ordinal=1)])
    ch2 = os.path.join(tmp, "codex-anchor")
    write_ev(rollout_file(ch2, t_anchor), [
        ev_tc(U(1000, 500, 0, 10), U(1000, 500, 0, 10), ordinal=1)])
    env2 = dict(base_env)
    env2["HOME"] = home2
    env2["CODEX_HOME"] = ch2
    ca = spawn(env2)
    _l1, l2 = rd(ca, t_anchor)
    assert "CH50.00%" in l2 and "CH99.00%" not in l2, \
        "CODEX_HOME not anchored (decoy HOME/.codex used?): %r" % l2
    print("CODEX_HOME anchoring evidence: decoy under HOME/.codex ignored, "
          "CH50.00% from CODEX_HOME")


    # ---- C7 regression assertions (new; red before the C7-3/4/5 fixes) ----
    c7_fail = []

    def _nid():
        nonlocal rid
        rid += 1
        return rid

    # C7-3: 16 exclusively locked state_*.sqlite must share one 0.25s budget
    ch_locks = os.path.join(tmp, "c7-locks")
    os.makedirs(ch_locks, exist_ok=True)
    holders = []
    try:
        for i in range(16):
            db = os.path.join(ch_locks, "state_%02d.sqlite" % i)
            _mk_sqlite(db, [
                "CREATE TABLE threads (id TEXT, rollout_path TEXT, cwd TEXT, "
                "model TEXT, reasoning_effort TEXT, created_at_ms INTEGER, "
                "updated_at_ms INTEGER)",
                "INSERT INTO threads VALUES (?,?,?,?,?,?,?)"],
                [None, ("t-lock", "/nonexistent", "/tmp", "Model", "", 0, 0)])
            holders.append(_start_sqlite_lock_holder(db))
        env_locks = dict(base_env)
        env_locks["CODEX_HOME"] = ch_locks
        clk = spawn(env_locks)
        max_lock_dt = 0.0
        for k in range(3):
            t0 = time.monotonic()
            reply = clk.request(read_result(
                _nid(), {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                    nogit, "Model", thread_id="t-lock")}}), timeout=5.0)
            dt = time.monotonic() - t0
            if dt > max_lock_dt:
                max_lock_dt = dt
            _t, lines, _x = tree_from_reply(reply, "C7-3 locked sqlite")
            assert len(lines) == 2, "C7-3 tree lines=%r" % (lines,)
            assert dt <= 1.5, \
                "C7-3 read %d took %.3fs > 1.5s (16 locked sqlite)" % (k + 1, dt)
        print("C7-3 locked sqlite evidence: 3 reads max=%.3fs" % max_lock_dt)
    except AssertionError as exc:
        c7_fail.append(str(exc))
    finally:
        for hp in holders:
            _stop_sqlite_holder(hp)

    # C7-4a: threads with only id/rollout_path/cwd/model still resolves row;
    #        missing reasoning_effort/created_at_ms become None (no exception)
    try:
        ch4 = os.path.join(tmp, "c7-cols")
        os.makedirs(ch4, exist_ok=True)
        tid4 = "t-c7-cols"
        r4 = rollout_file(ch4, tid4)
        write_ev(r4, [ev_tc(U(1000, 500, 0, 10), U(1000, 500, 0, 10), ordinal=1)])
        db4 = os.path.join(ch4, "state_5.sqlite")
        cwd4 = os.path.join(tmp, "cwd-from-db")
        _mk_sqlite(db4, [
            "CREATE TABLE threads (id TEXT, rollout_path TEXT, cwd TEXT, model TEXT)",
            "INSERT INTO threads VALUES (?,?,?,?)"],
            [None, (tid4, r4, cwd4, "DbModel")])
        env4 = dict(base_env)
        env4["CODEX_HOME"] = ch4
        c4 = spawn(env4)
        reply = c4.request(read_result(
            _nid(), {"uri": URI, "_meta": {STATE_META_KEY: {
                "thread": {"id": tid4}}}}))
        _t, lines, _x = tree_from_reply(reply, "C7-4a columns")
        assert "cwd-from-db" in lines[0] and "DbModel" in lines[1], \
            "C7-4a columns missing: %r" % (lines,)
        assert "CH50.00%" in lines[1], "C7-4a rollout not consumed: %r" % (lines[1],)
    except AssertionError as exc:
        c7_fail.append(str(exc))

    # C7-4b: database without threads table is skipped safely
    try:
        ch4b = os.path.join(tmp, "c7-notables")
        os.makedirs(ch4b, exist_ok=True)
        _mk_sqlite(os.path.join(ch4b, "state_5.sqlite"),
                   ["CREATE TABLE other (x INTEGER)", "INSERT INTO other VALUES (?)"],
                   [None, (1,)])
        env4b = dict(base_env)
        env4b["CODEX_HOME"] = ch4b
        c4b = spawn(env4b)
        reply = c4b.request(read_result(
            _nid(), {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                nogit, "Model", thread_id="t-c7-notables")}}))
        _t, lines, _x = tree_from_reply(reply, "C7-4b no threads")
        assert len(lines) == 2, "C7-4b tree lines=%r" % (lines,)
    except AssertionError as exc:
        c7_fail.append(str(exc))

    # C7-5a: rollout_path outside CODEX_HOME (even with CH90%) is not consumed
    try:
        ch5 = os.path.join(tmp, "c7-anchor-a")
        os.makedirs(ch5, exist_ok=True)
        tid5 = "t-c7-anchor"
        outside = os.path.join(tmp, "outside-codex",
                               "rollout-2026-01-01T00-00-00-%s.jsonl" % tid5)
        write_ev(outside, [ev_tc(U(1000, 900, 0, 10),
                                 U(1000, 900, 0, 10), ordinal=1)])
        write_state_db(ch5, [{"id": tid5, "rollout_path": outside,
                              "cwd": nogit, "model": "Model"}])
        env5 = dict(base_env)
        env5["CODEX_HOME"] = ch5
        c5 = spawn(env5)
        reply = c5.request(read_result(
            _nid(), {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                nogit, "Model", thread_id=tid5)}}))
        _t, lines, _x = tree_from_reply(reply, "C7-5a outside")
        assert "CH90.00%" not in lines[1] and "CH" not in lines[1], \
            "C7-5a consumed rollout outside CODEX_HOME: %r" % (lines[1],)
    except AssertionError as exc:
        c7_fail.append(str(exc))

    # C7-5b: positive control, same rollout under sessions/ is consumed
    try:
        ch5b = os.path.join(tmp, "c7-anchor-b")
        os.makedirs(ch5b, exist_ok=True)
        tid5b = "t-c7-anchor-b"
        rp = rollout_file(ch5b, tid5b)
        write_ev(rp, [ev_tc(U(1000, 900, 0, 10),
                            U(1000, 900, 0, 10), ordinal=1)])
        write_state_db(ch5b, [{"id": tid5b, "rollout_path": rp,
                               "cwd": nogit, "model": "Model"}])
        env5b = dict(base_env)
        env5b["CODEX_HOME"] = ch5b
        c5b = spawn(env5b)
        reply = c5b.request(read_result(
            _nid(), {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                nogit, "Model", thread_id=tid5b)}}))
        _t, lines, _x = tree_from_reply(reply, "C7-5b inside")
        assert "CH90.00%" in lines[1], "C7-5b control not consumed: %r" % (lines[1],)
    except AssertionError as exc:
        c7_fail.append(str(exc))

    # C7-5c: CODEX_HOME symlink to real dir, DB stores physical path -> ok
    try:
        real5 = os.path.join(tmp, "c7-anchor-real")
        link5 = os.path.join(tmp, "c7-anchor-link")
        os.makedirs(real5, exist_ok=True)
        os.symlink(real5, link5)
        tid5c = "t-c7-anchor-c"
        rp5 = rollout_file(real5, tid5c)
        write_ev(rp5, [ev_tc(U(1000, 900, 0, 10),
                             U(1000, 900, 0, 10), ordinal=1)])
        write_state_db(real5, [{"id": tid5c,
                                "rollout_path": os.path.realpath(rp5),
                                "cwd": nogit, "model": "Model"}])
        env5c = dict(base_env)
        env5c["CODEX_HOME"] = link5
        c5c = spawn(env5c)
        reply = c5c.request(read_result(
            _nid(), {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                nogit, "Model", thread_id=tid5c)}}))
        _t, lines, _x = tree_from_reply(reply, "C7-5c symlink")
        assert "CH90.00%" in lines[1], \
            "C7-5c symlinked CODEX_HOME rejected physical path: %r" % (lines[1],)
    except AssertionError as exc:
        c7_fail.append(str(exc))

    assert not c7_fail, "C7 failures: " + " | ".join(c7_fail)
    # C8: sessions/ fallback must apply the same CODEX_HOME containment check
    c8_fail = []
    try:
        ch8a = os.path.join(tmp, "c8-symlink-out")
        os.makedirs(ch8a, exist_ok=True)
        tid8a = "t-c8-out"
        outside8 = os.path.join(tmp, "outside-c8",
                                "rollout-2026-01-01T00-00-00-%s.jsonl" % tid8a)
        write_ev(outside8, [ev_tc(U(1000, 900, 0, 10),
                                  U(1000, 900, 0, 10), ordinal=1)])
        link8a = rollout_file(ch8a, tid8a)
        os.makedirs(os.path.dirname(link8a), exist_ok=True)
        os.symlink(outside8, link8a)
        env8a = dict(base_env)
        env8a["CODEX_HOME"] = ch8a
        c8a = spawn(env8a)
        reply = c8a.request(read_result(
            _nid(), {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                nogit, "Model", thread_id=tid8a)}}))
        _t, lines, _x = tree_from_reply(reply, "C8a sessions symlink out")
        assert "CH90.00%" not in lines[1] and "CH" not in lines[1], \
            "C8a consumed sessions symlink escaping CODEX_HOME: %r" % (lines[1],)
    except AssertionError as exc:
        c8_fail.append(str(exc))
    try:
        ch8b = os.path.join(tmp, "c8-symlink-in")
        os.makedirs(ch8b, exist_ok=True)
        tid8b = "t-c8-in"
        target8b = os.path.join(ch8b, "sessions", "2026", "01", "01",
                                "rollout-2026-01-02T00-00-00-%s.jsonl" % tid8b)
        write_ev(target8b, [ev_tc(U(1000, 900, 0, 10),
                                  U(1000, 900, 0, 10), ordinal=1)])
        link8b = rollout_file(ch8b, tid8b)
        os.symlink(target8b, link8b)
        env8b = dict(base_env)
        env8b["CODEX_HOME"] = ch8b
        c8b = spawn(env8b)
        reply = c8b.request(read_result(
            _nid(), {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                nogit, "Model", thread_id=tid8b)}}))
        _t, lines, _x = tree_from_reply(reply, "C8b sessions symlink in")
        assert "CH90.00%" in lines[1], \
            "C8b rejected in-home sessions symlink: %r" % (lines[1],)
    except AssertionError as exc:
        c8_fail.append(str(exc))
    assert not c8_fail, "C8 failures: " + " | ".join(c8_fail)


    # ---- C10 A1-A5 regression assertions ----
    c10_fail = []

    # A1: same-path rollout replaced by a larger file resets state
    try:
        ch = os.path.join(tmp, "c10-replace")
        os.makedirs(ch, exist_ok=True)
        tid = "t-c10-replace"
        rp = rollout_file(ch, tid)
        write_ev(rp, [ev_tc(U(1000, 900, 0, 10), U(1000, 900, 0, 10), ordinal=1)])
        env = dict(base_env)
        env["CODEX_HOME"] = ch
        c = spawn(env)
        _l1, l2 = rd(c, tid)
        assert "CH90.00%" in l2 and "R900" in l2, "A1 setup: %r" % l2
        newp = rp + ".new"
        with open(newp, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(ev_tc(U(1000, 100, 0, 10),
                                      U(2000, 300, 0, 20), ordinal=1)) + "\n")
            for i in range(8):
                fh.write('{"timestamp":"2026-01-01T00:00:00Z","ordinal":%d,'
                         '"type":"response_item","payload":{"type":"message",'
                         '"content":"%s"}}\n' % (i + 2, "z" * 160))
        os.replace(newp, rp)
        _l1, l2 = rd(c, tid)
        assert "CH10.00%" in l2 and "R300" in l2 and "CH90.00%" not in l2, \
            "A1 replaced rollout kept old state: %r" % l2
    except AssertionError as exc:
        c10_fail.append(str(exc))

    # A2: sessions fallback respects the read deadline (fault-injected getmtime)
    try:
        ch = os.path.join(tmp, "c10-sessions-slow")
        tid = "t-c10-slow"
        sess = os.path.join(ch, "sessions")
        for i in range(200):
            d = os.path.join(sess, "2026", "01", "01", "d%03d" % i)
            os.makedirs(d, exist_ok=True)
            rp = os.path.join(d, "rollout-2026-01-01T00-00-00-%s.jsonl" % tid)
            write_ev(rp, [ev_tc(U(1000, 800 + i, 0, 10),
                                U(1000, 800 + i, 0, 10), ordinal=1)])
        site = os.path.join(tmp, "c10-site")
        os.makedirs(site, exist_ok=True)
        with open(os.path.join(site, "sitecustomize.py"), "w") as fh:
            fh.write("import os, time\n"
                     "_orig = os.path.getmtime\n"
                     "def _slow(p):\n"
                     "    d = os.environ.get('C10_SLOW_DIR', '')\n"
                     "    if d and str(p).startswith(d):\n"
                     "        time.sleep(0.01)\n"
                     "    return _orig(p)\n"
                     "os.path.getmtime = _slow\n")
        env = dict(base_env)
        env["CODEX_HOME"] = ch
        env["C10_SLOW_DIR"] = sess
        env["PYTHONPATH"] = site + (os.pathsep + env["PYTHONPATH"]
                                    if env.get("PYTHONPATH") else "")
        c = spawn(env)
        t0 = time.monotonic()
        reply = c.request(read_result(
            _nid(), {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                nogit, "Model", thread_id=tid)}}), timeout=5.0)
        dt = time.monotonic() - t0
        _t, lines, _x = tree_from_reply(reply, "A2 sessions slow")
        assert len(lines) == 2, "A2 tree lines=%r" % (lines,)
        assert dt <= 1.5, "A2 sessions fallback took %.3fs > 1.5s" % dt
        assert "CH99.90%" in lines[1], \
            "A2 sessions deadline returned stale candidate: %r" % (lines[1],)
    except AssertionError as exc:
        c10_fail.append(str(exc))

    # A3: postTokens == 0 renders 0.00%/window
    try:
        ch = os.path.join(tmp, "c10-post0")
        os.makedirs(ch, exist_ok=True)
        tid = "t-c10-post0"
        write_ev(rollout_file(ch, tid), [
            ev_task_started(1000000, ordinal=1),
            ev_compacted({"compactMetadata": {"postTokens": 0}}, ordinal=2)])
        env = dict(base_env)
        env["CODEX_HOME"] = ch
        c = spawn(env)
        _l1, l2 = rd(c, tid)
        assert line2_ctx_token(l2) == "0.00%/1M", \
            "A3 postTokens=0 hidden/wrong: %r" % l2
    except AssertionError as exc:
        c10_fail.append(str(exc))

    # A4: thread lookup cache (miss TTL 2s, hit TTL 10s, switch immediate)
    try:
        ch = os.path.join(tmp, "c10-cache")
        os.makedirs(ch, exist_ok=True)
        tid = "t-c10-cache"
        site = os.path.join(tmp, "c10-cache-site")
        os.makedirs(site, exist_ok=True)
        connlog = os.path.join(tmp, "c10-conn.log")
        open(connlog, "w").close()
        with open(os.path.join(site, "sitecustomize.py"), "w") as fh:
            fh.write("import os, sqlite3\n"
                     "_orig = sqlite3.connect\n"
                     "def _c(*a, **k):\n"
                     "    p = os.environ.get('C10_CONN_LOG')\n"
                     "    if p:\n"
                     "        open(p, 'a').write('x\\n')\n"
                     "    return _orig(*a, **k)\n"
                     "sqlite3.connect = _c\n")
        env = dict(base_env)
        env["CODEX_HOME"] = ch
        env["C10_CONN_LOG"] = connlog
        env["PYTHONPATH"] = site + (os.pathsep + env["PYTHONPATH"]
                                    if env.get("PYTHONPATH") else "")
        c = spawn(env)
        _l1, l2 = rd(c, tid)
        assert "CH" not in l2, "A4 initial unknown thread: %r" % l2
        assert _log_lines(connlog) == 0
        rp = rollout_file(ch, tid)
        write_ev(rp, [ev_tc(U(1000, 900, 0, 10), U(1000, 900, 0, 10), ordinal=1)])
        write_state_db(ch, [{"id": tid, "rollout_path": rp,
                             "cwd": nogit, "model": "Model"}])
        _l1, l2 = rd(c, tid)
        assert "CH" not in l2, \
            "A4 negative cache not used (miss TTL): %r" % l2
        assert _log_lines(connlog) == 0, \
            "A4 negative cache hit reopened sqlite: %d" % _log_lines(connlog)
        time.sleep(2.1)
        _l1, l2 = rd(c, tid)
        assert "CH90.00%" in l2, "A4 cache did not expire after 2s: %r" % l2
        conns = _log_lines(connlog)
        assert conns == 1, "A4 first resolve connections=%d" % conns
        _l1, l2 = rd(c, tid)
        assert "CH90.00%" in l2 and _log_lines(connlog) == conns, \
            "A4 hit cache reopened sqlite: %r conns=%d" % (l2, _log_lines(connlog))
        # DB path change invalidates the cached hit immediately
        rp2 = rollout_file(ch, "t-c10-other")
        write_ev(rp2, [ev_tc(U(1000, 300, 0, 10), U(1000, 300, 0, 10), ordinal=1)])
        write_state_db(ch, [{"id": tid, "rollout_path": rp2,
                             "cwd": nogit, "model": "Model"}])
        _l1, l2 = rd(c, tid)
        assert "CH30.00%" in l2, "A4 DB path change not refreshed: %r" % l2
        # thread switch is immediate
        tid2 = "t-c10-switch"
        rp3 = rollout_file(ch, tid2)
        write_ev(rp3, [ev_tc(U(1000, 400, 0, 10), U(1000, 400, 0, 10), ordinal=1)])
        write_state_db(ch, [{"id": tid, "rollout_path": rp2,
                             "cwd": nogit, "model": "Model"},
                            {"id": tid2, "rollout_path": rp3,
                             "cwd": nogit, "model": "Model"}])
        _l1, l2 = rd(c, tid2)
        assert "CH40.00%" in l2, "A4 thread switch not immediate: %r" % l2
    except AssertionError as exc:
        c10_fail.append(str(exc))

    # A4b: sessions fallback thread cache invalidates on rollout rename/delete
    try:
        ch = os.path.join(tmp, "c10-cache-rename")
        os.makedirs(ch, exist_ok=True)
        tid = "t-c10-rename"
        rp = rollout_file(ch, tid)
        write_ev(rp, [ev_tc(U(1000, 900, 0, 10), U(1000, 900, 0, 10),
                            ordinal=1)])
        env = dict(base_env)
        env["CODEX_HOME"] = ch
        c = spawn(env)
        _l1, l2 = rd(c, tid)
        assert "CH90.00%" in l2, "A4b initial sessions resolve: %r" % l2
        rp2 = os.path.join(os.path.dirname(rp),
                           "rollout-2026-01-01T00-00-01-%s.jsonl" % tid)
        os.rename(rp, rp2)
        _l1, l2 = rd(c, tid)
        assert "CH90.00%" in l2, \
            "A4b renamed rollout kept stale cached path: %r" % l2
        os.unlink(rp2)
        _l1, l2 = rd(c, tid)
        assert "CH" not in l2, \
            "A4b deleted rollout kept cached path: %r" % l2
    except AssertionError as exc:
        c10_fail.append(str(exc))

    # A5: idle git TTL backoff via test knobs (idle_after=0.2, idle_ttl=0.5)
    try:
        ch = os.path.join(tmp, "c10-gitidle")
        os.makedirs(ch, exist_ok=True)
        gdir = os.path.join(tmp, "c10-gitcwd")
        os.makedirs(gdir, exist_ok=True)
        fakebin = os.path.join(tmp, "c10-fakebin")
        os.makedirs(fakebin, exist_ok=True)
        glog = os.path.join(tmp, "c10-git.log")
        open(glog, "w").close()
        _write_exec(os.path.join(fakebin, "git"),
                    "#!/bin/sh\n"
                    "printf 'x\\n' >> \"$FAKE_GIT_LOG\"\n"
                    "printf '# branch.head main\\n# branch.ab +1 -2\\n'\n")
        env = dict(base_env)
        env["CODEX_HOME"] = ch
        env["PATH"] = fakebin + os.pathsep + env.get("PATH", "")
        env["FAKE_GIT_LOG"] = glog
        env["WREN_CODEX_GIT_IDLE_S"] = "0.2"
        env["WREN_CODEX_GIT_IDLE_TTL_S"] = "0.5"
        c = spawn(env)
        ua = {"total": {"total_input_tokens": 1000, "output_tokens": 10,
                        "cache_read_input_tokens": 900,
                        "cache_write_input_tokens": 0}}
        ub = {"total": {"total_input_tokens": 2000, "output_tokens": 20,
                        "cache_read_input_tokens": 1800,
                        "cache_write_input_tokens": 0}}

        def read_git(usage):
            st = snapshot(gdir, "Model", usage=usage)
            _t, lines, _x = tree_from_reply(c.request(read_result(
                _nid(), {"uri": URI, "_meta": {STATE_META_KEY: st}})),
                "A5 git idle")
            return lines

        read_git(ua)
        assert _log_lines(glog) == 1, "A5 first git spawn=%d" % _log_lines(glog)
        time.sleep(0.3)
        read_git(ua)
        assert _log_lines(glog) == 1, "A5 idle TTL not applied yet: %d" % _log_lines(glog)
        time.sleep(0.3)
        read_git(ua)
        assert _log_lines(glog) == 2, "A5 idle TTL did not expire: %d" % _log_lines(glog)
        read_git(ub)
        assert _log_lines(glog) == 2, \
            "A5 activity did not restore active TTL: %d" % _log_lines(glog)
        time.sleep(0.1)
        read_git(ub)
        assert _log_lines(glog) == 2, \
            "A5 active window respawned git: %d" % _log_lines(glog)
        time.sleep(0.45)
        read_git(ub)
        assert _log_lines(glog) == 3, \
            "A5 idle TTL did not return after activity aged: %d" % _log_lines(glog)
    except AssertionError as exc:
        c10_fail.append(str(exc))

    assert not c10_fail, "C10 metric failures: " + " | ".join(c10_fail)

    # ---- C12b: numeric state db order + dead tree cache removal ----
    c12b_fail = []
    try:
        ch = os.path.join(tmp, "c12b-db-order")
        os.makedirs(ch, exist_ok=True)
        tid = "t-c12b-order"
        for name, model in (("state_9.sqlite", "OLD9"),
                            ("state_10.sqlite", "NEW10"),
                            ("state_bad.sqlite", "BAD")):
            db = os.path.join(ch, name)
            con = sqlite3.connect(db)
            try:
                con.execute(
                    "CREATE TABLE threads (id TEXT, rollout_path TEXT, "
                    "cwd TEXT, model TEXT, reasoning_effort TEXT, "
                    "created_at_ms INTEGER, updated_at_ms INTEGER)")
                con.execute(
                    "INSERT INTO threads VALUES (?,?,?,?,?,?,?)",
                    (tid, "/nonexistent", "/tmp", model, "", 0, 0))
                con.commit()
            finally:
                con.close()
        env = dict(base_env)
        env["CODEX_HOME"] = ch
        c = spawn(env)
        _l1, l2 = rd(c, tid, model="")
        assert "NEW10" in l2 and "OLD9" not in l2 and "BAD" not in l2, \
            "C12b A1 state db order wrong: %r" % l2
    except AssertionError as exc:
        c12b_fail.append(str(exc))
    try:
        src = open(PAYLOAD, encoding="utf-8").read()
        assert "_THREAD_STATE" not in src, \
            "C12b A2 dead _THREAD_STATE still present"
    except AssertionError as exc:
        c12b_fail.append(str(exc))
    assert not c12b_fail, "C12b metric failures: " + " | ".join(c12b_fail)

    # C13: same-inode in-place rollout rewrite (mtime increases, size grows)
    try:
        ch = os.path.join(tmp, "c13-inplace")
        os.makedirs(ch, exist_ok=True)
        tid = "t-c13-inplace"
        rp = rollout_file(ch, tid)
        write_ev(rp, [ev_tc(U(1000, 900, 0, 10), U(1000, 900, 0, 10),
                            ordinal=1)])
        env = dict(base_env)
        env["CODEX_HOME"] = ch
        c = spawn(env)
        _l1, l2 = rd(c, tid)
        assert "CH90.00%" in l2, "C13 initial CH90: %r" % l2
        ino = os.stat(rp).st_ino
        mt0 = os.stat(rp).st_mtime_ns
        time.sleep(0.02)
        with open(rp, "wb") as fh:
            fh.write((json.dumps(ev_tc(U(1000, 100, 0, 10),
                                       U(2000, 300, 0, 20), ordinal=1))
                      + "\n").encode("utf-8"))
            fh.write(b'{"timestamp":"2026-01-01T00:00:00Z","ordinal":9,'
                     b'"type":"response_item","payload":{"type":"message",'
                     b'"content":"' + b"z" * 400 + b'"}}\n')
        st2 = os.stat(rp)
        assert st2.st_ino == ino and st2.st_mtime_ns > mt0, \
            "C13 fixture did not rewrite same inode with newer mtime"
        _l1, l2 = rd(c, tid)
        assert "CH10.00%" in l2 and "CH90.00%" not in l2, \
            "C13 same-inode rewrite kept stale state: %r" % l2
    except AssertionError as exc:
        c12b_fail.append(str(exc))
    assert not c12b_fail, "C13 metric failures: " + " | ".join(c12b_fail)


def _hang_git_files(tmp):
    hangbin = os.path.join(tmp, "hangbin")
    os.makedirs(hangbin, exist_ok=True)
    hlog = os.path.join(tmp, "hang.log")
    open(hlog, "w").close()
    _write_exec(os.path.join(hangbin, "git"),
                "#!/bin/sh\n"
                "printf 'x\\n' >> \"$FAKE_GIT_LOG\"\n"
                + shlex.quote(sys.executable)
                + " -c 'import time; time.sleep(60)' \"$FAKE_GIT_TAG\" &\n"
                "sleep 60\n")
    return hangbin, hlog


def test_signals(spawn, base_env, home, tmp, script):
    """Failure paths: git timeout/signals with tagged grandchild, SQLite lock,
    bad JSON, truncated rollout, stdin EOF; rc=0, valid two-line tree where a
    reply is due, empty stderr, and no residual children/zombies."""
    os.makedirs(tmp, exist_ok=True)
    nogit = os.path.join(tmp, "nogit")
    gdir = os.path.join(tmp, "gitdir")
    os.makedirs(gdir, exist_ok=True)
    hangbin, hlog = _hang_git_files(tmp)
    ch_hang = os.path.join(tmp, "codex-hang")
    os.makedirs(ch_hang, exist_ok=True)

    def hang_env(tag):
        e = dict(base_env)
        e["PATH"] = hangbin + os.pathsep + base_env.get("PATH", "")
        e["FAKE_GIT_LOG"] = hlog
        e["FAKE_GIT_TAG"] = tag
        e["CODEX_HOME"] = ch_hang
        return e

    # git timeout: ~0.8s, valid tree, tagged grandchild gone, server alive
    tag = "codexsig-%d-timeout" % os.getpid()
    cg = spawn(hang_env(tag))
    t0 = time.monotonic()
    reply = cg.request(read_result(
        1, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(gdir, "Model")}}),
        timeout=5.0)
    dt = time.monotonic() - t0
    assert 0.5 <= dt <= 1.5, "signals git timeout read took %.2fs" % dt
    _t, lines, _x = tree_from_reply(reply, "signals git timeout")
    assert "main" not in lines[0] and lines[0].endswith(" | codex"), lines[0]
    assert_tag_gone(tag, 1.5, "signals git timeout")
    pong = cg.request({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert pong.get("result") == {}, "server unhealthy after git timeout"

    # SQLite exclusive lock: read degrades quickly to a valid tree
    ch_lock = os.path.join(tmp, "codex-lock")
    os.makedirs(ch_lock, exist_ok=True)
    db = os.path.join(ch_lock, "state_5.sqlite")
    con = sqlite3.connect(db, isolation_level=None)
    try:
        con.execute(
            "CREATE TABLE threads (id TEXT, rollout_path TEXT, cwd TEXT, "
            "model TEXT, reasoning_effort TEXT, created_at_ms INTEGER, "
            "updated_at_ms INTEGER)")
        con.execute(
            "INSERT INTO threads VALUES ('t-lock', '/nonexistent', ?, "
            "'Model', '', 0, 0)", (gdir,))
        con.execute("BEGIN EXCLUSIVE")
        env_lock = dict(base_env)
        env_lock["CODEX_HOME"] = ch_lock
        cl = spawn(env_lock)
        t0 = time.monotonic()
        reply = cl.request(read_result(
            1, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                gdir, "Model", thread_id="t-lock")}}), timeout=5.0)
        dt = time.monotonic() - t0
        assert dt <= 1.2, "sqlite lock read took %.2fs" % dt
        _t, lines, _x = tree_from_reply(reply, "sqlite lock")
        assert len(lines) == 2
    finally:
        try:
            con.execute("ROLLBACK")
        except Exception:
            pass
        con.close()

    # bad JSON / invalid lines in rollout are skipped; valid lines still count
    ch_bad = os.path.join(tmp, "codex-badjson")
    t_bad = "t-badjson"
    rpath = rollout_file(ch_bad, t_bad)
    os.makedirs(os.path.dirname(rpath), exist_ok=True)
    with open(rpath, "wb") as fh:
        fh.write(b"{not json at all\n")
        fh.write(b"\xff\xfe{\"broken\": \n")
        fh.write((json.dumps(ev_tc(U(1000, 500, 0, 10),
                                   U(1000, 500, 0, 10), ordinal=1)) + "\n").encode())
        fh.write(b"{\"unterminated\": \n")
    env_bad = dict(base_env)
    env_bad["CODEX_HOME"] = ch_bad
    cb = spawn(env_bad)
    reply = cb.request(read_result(
        1, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
            nogit, "Model", thread_id=t_bad)}}))
    _t, lines, _x = tree_from_reply(reply, "bad json rollout")
    assert "CH50.00%" in lines[1], lines[1]
    # malformed JSON-RPC line on stdin -> -32700, then still serves
    cb.send_raw(b"{bad stdin json\n")
    er = cb.read_line(timeout=5.0)
    assert er.get("error", {}).get("code") == -32700, er
    pong = cb.request({"jsonrpc": "2.0", "id": 3, "method": "ping"})
    assert pong.get("result") == {}

    # truncated rollout (partial last line without newline)
    ch_tr = os.path.join(tmp, "codex-trunc")
    t_tr = "t-truncsig"
    rpath = rollout_file(ch_tr, t_tr)
    os.makedirs(os.path.dirname(rpath), exist_ok=True)
    with open(rpath, "wb") as fh:
        fh.write((json.dumps(ev_tc(U(1000, 250, 0, 10),
                                   U(1000, 250, 0, 10), ordinal=1)) + "\n").encode())
        fh.write(b'{"type":"event_msg","payload":{"type":"token_c')
    env_tr = dict(base_env)
    env_tr["CODEX_HOME"] = ch_tr
    ctr = spawn(env_tr)
    reply = ctr.request(read_result(
        1, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
            nogit, "Model", thread_id=t_tr)}}))
    _t, lines, _x = tree_from_reply(reply, "truncated rollout")
    assert "CH25.00%" in lines[1], lines[1]

    # stdin EOF: clean rc=0, empty stderr, no output
    env_eof = dict(base_env)
    env_eof["CODEX_HOME"] = os.path.join(tmp, "codex-eof")
    os.makedirs(env_eof["CODEX_HOME"], exist_ok=True)
    ceof = spawn(env_eof)
    fin = ceof.finish(timeout=5.0)
    assert not fin["timed_out"] and fin["rc"] == 0, fin
    assert fin["stderr"] == b"" and fin["extra"] == b"", fin

    # SIGTERM/SIGHUP/SIGINT during a hung git read: two-line reply already
    # observed in the session, then clean rc=0, empty stderr, whole tree gone
    for sig_name in ("SIGTERM", "SIGHUP", "SIGINT"):
        sig = getattr(signal, sig_name)
        tag = "codexsig-%d-%s" % (os.getpid(), sig_name)
        cs = spawn(hang_env(tag))
        _t, lines, _x = tree_from_reply(cs.request(read_result(
            10, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                nogit, "Model")}})), "pre-signal read")
        assert len(lines) == 2
        cs.send_obj(read_result(
            11, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(gdir, "Model")}}))
        deadline = time.time() + 3.0
        while time.time() < deadline and not tag_rows(tag):
            time.sleep(0.02)
        assert tag_rows(tag), "hung git did not start for %s" % sig_name
        os.kill(cs.p.pid, sig)
        fin = cs.finish(timeout=5.0)
        assert not fin["timed_out"], "%s: server did not exit" % sig_name
        assert fin["rc"] == 0, "%s: rc=%r" % (sig_name, fin["rc"])
        assert fin["stderr"] == b"", "%s: stderr=%r" % (sig_name, fin["stderr"])
        assert b"Traceback" not in fin["stderr"]
        assert_tag_gone(tag, 1.5, "signals " + sig_name)


def _proc_cputime(pid):
    r = subprocess.run(["ps", "-o", "cputime=", "-p", str(pid)],
                       capture_output=True, text=True, timeout=10)
    s = r.stdout.strip()
    if not s:
        return 0.0
    days = 0
    if "-" in s:
        d, s = s.split("-", 1)
        days = int(d)
    parts = s.split(":")
    if len(parts) == 3:
        secs = int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    elif len(parts) == 2:
        secs = int(parts[0]) * 60 + float(parts[1])
    else:
        secs = float(parts[0])
    return days * 86400 + secs


def _bench_rollout(path, thread_id, target_bytes):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pad = "x" * 120
    size = 0
    i = 0
    with open(path, "w", encoding="utf-8") as fh:
        first = json.dumps(ev_session(thread_id))
        fh.write(first + "\n")
        size += len(first) + 1
        while size < target_bytes:
            if i % 500 == 0 and i % 5000 != 0:
                line = json.dumps(ev_tc(U(1000 + i, 400 + (i % 100), 0, 10),
                                        U(1000 + i, 400 + (i % 100), 0, 10),
                                        window=200000, ordinal=i + 1)) + "\n"
            elif i % 700 == 0:
                line = json.dumps(ev_tur(U(1200 + i, 600, 0, 12),
                                         U(1200 + i, 600, 0, 12),
                                         ordinal=i + 1)) + "\n"
            elif i % 5000 == 0 and i > 0:
                line = json.dumps(ev_compacted(ordinal=i + 1)) + "\n"
            elif i % 4000 == 0 and i > 0:
                line = json.dumps(ev_task_complete(6600, ordinal=i + 1)) + "\n"
            else:
                line = ('{"timestamp":"2026-01-01T00:00:00Z","ordinal":%d,'
                        '"type":"response_item","payload":{"type":"message",'
                        '"content":"%s"}}\n' % (i, pad))
            fh.write(line)
            size += len(line.encode("utf-8"))
            i += 1
        # final unique markers: CH87.50% and TTFT 12s
        fh.write(json.dumps(ev_tc(U(8000, 7000, 0, 5),
                                  U(1000000, 900000, 0, 500),
                                  window=200000, ordinal=i + 10)) + "\n")
        fh.write(json.dumps(ev_task_complete(12345, ordinal=i + 11)) + "\n")
    return os.path.getsize(path)


def test_bench(spawn, base_env, home, tmp, script):
    """50/100 MiB rollout convergence, per-read <=1.5s, hot/incr CPU <=20% of
    cold, 100-read LRU rotation RSS bound, plus failure-path recheck."""
    nogit = os.path.join(tmp, "nogit")
    seq = [0]

    def next_id():
        seq[0] += 1
        return 10000 + seq[0]

    for size_mb in (50, 100):
        ch = os.path.join(tmp, "codex-bench-%d" % size_mb)
        os.makedirs(ch, exist_ok=True)
        tid = "bench-%d" % size_mb
        path = rollout_file(ch, tid)
        actual = _bench_rollout(path, tid, size_mb * 1024 * 1024)
        env = dict(base_env)
        env["CODEX_HOME"] = ch
        cl = spawn(env)
        pid = cl.p.pid

        def poll(marker, max_reads):
            durs = []
            lines = ["", ""]
            for _ in range(max_reads):
                t0 = time.monotonic()
                reply = cl.request(read_result(
                    next_id(), {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                        nogit, "Model", thread_id=tid)}}), timeout=5.0)
                dt = time.monotonic() - t0
                durs.append(dt)
                assert dt <= 1.5, "%dMiB read %.3fs > 1.5s" % (size_mb, dt)
                _t, lines, _x = tree_from_reply(reply, "bench %d" % size_mb)
                if marker in lines[1]:
                    return len(durs), durs, lines
            raise AssertionError("%dMiB rollout did not converge to %r in %d "
                                 "reads (last=%r)" % (size_mb, marker, max_reads, lines[1]))

        cpu0 = _proc_cputime(pid)
        cold_reads, cold_d, _ = poll("CH87.50%", 260)
        cpu1 = _proc_cputime(pid)
        cold_cpu = cpu1 - cpu0
        assert cold_cpu > 0, "cold CPU not measurable"
        # hot: 20 reads at EOF
        hot_d = []
        for _ in range(20):
            t0 = time.monotonic()
            reply = cl.request(read_result(
                next_id(), {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                    nogit, "Model", thread_id=tid)}}), timeout=5.0)
            dt = time.monotonic() - t0
            assert dt <= 1.5, "hot read %.3fs > 1.5s" % dt
            hot_d.append(dt)
            _t, lines, _x = tree_from_reply(reply, "bench hot")
        hot_cpu = _proc_cputime(pid) - cpu1
        assert hot_cpu <= 0.20 * cold_cpu, \
            "%dMiB hot CPU %.3fs > 20%% of cold %.3fs" % (size_mb, hot_cpu, cold_cpu)
        # incremental: append 1 MiB then poll to new marker CH62.50%
        cpu2 = _proc_cputime(pid)
        pad = "y" * 120
        with open(path, "a", encoding="utf-8") as fh:
            written = 0
            j = 0
            while written < 1024 * 1024:
                line = ('{"timestamp":"2026-01-01T00:00:00Z","ordinal":%d,'
                        '"type":"response_item","payload":{"type":"message",'
                        '"content":"%s"}}\n' % (j, pad))
                fh.write(line)
                written += len(line.encode("utf-8"))
                j += 1
            fh.write(json.dumps(ev_tc(U(8000, 5000, 0, 5),
                                      U(1000000, 905000, 0, 500),
                                      window=200000, ordinal=j + 1)) + "\n")
        incr_reads, incr_d, _ = poll("CH62.50%", 40)
        incr_cpu = _proc_cputime(pid) - cpu2
        assert incr_cpu <= 0.20 * cold_cpu, \
            "%dMiB incr CPU %.3fs > 20%% of cold %.3fs" % (size_mb, incr_cpu, cold_cpu)
        max_read = max(cold_d + hot_d + incr_d)
        print("BENCH %dMiB(file=%dB): cold_reads=%d max_read=%.3fs avg=%.3fs "
              "cold_cpu=%.2fs; hot_reads=20 hot_cpu=%.2fs(%.1f%%); "
              "incr_reads=%d incr_cpu=%.2fs(%.1f%%)"
              % (size_mb, actual, cold_reads, max_read,
                 sum(cold_d) / len(cold_d), cold_cpu,
                 hot_cpu, hot_cpu / cold_cpu * 100.0,
                 incr_reads, incr_cpu, incr_cpu / cold_cpu * 100.0))

        # leak phase: warmup, then 100 reads rotating >64 threads and cwds
        leak_dirs = [os.path.join(tmp, "leakdirs-%d" % size_mb, "d%d" % i)
                     for i in range(70)]
        for d in leak_dirs:
            os.makedirs(d, exist_ok=True)

        def leak_read(k):
            st = snapshot(leak_dirs[k % 70], "Model",
                          thread_id="leak-%d-%d" % (size_mb, k % 70))
            t0 = time.monotonic()
            reply = cl.request(read_result(
                next_id(), {"uri": URI, "_meta": {STATE_META_KEY: st}}),
                timeout=5.0)
            dt = time.monotonic() - t0
            assert dt <= 1.5, "leak read %.3fs > 1.5s" % dt
            _t, lines, _x = tree_from_reply(reply, "bench leak")
            assert len(lines) == 2

        for k in range(5):
            leak_read(k)
        rss_warm = rss_kb(pid)
        max_rss = rss_warm
        for k in range(100):
            leak_read(5 + k)
            if k % 5 == 4:
                r = rss_kb(pid)
                if r > max_rss:
                    max_rss = r
        rss_end = rss_kb(pid)
        assert rss_warm > 0 and rss_end > 0, "could not read server RSS"
        assert max_rss <= 40 * 1024, \
            "%dMiB RSS %.1f MiB > 40 MiB" % (size_mb, max_rss / 1024.0)
        growth = rss_end - rss_warm
        assert growth <= 2048, \
            "%dMiB RSS grew %d KiB after warmup (>2 MiB)" % (size_mb, growth)
        print("BENCH %dMiB RSS: warm=%dKiB end=%dKiB max=%dKiB delta=%+dKiB "
              "(100 reads, 70 threads/cwds)" % (size_mb, rss_warm, rss_end,
                                                max_rss, growth))

    # failure paths rechecked in bench mode (from the card's bench criteria)
    sig_tmp = os.path.join(tmp, "sig")
    os.makedirs(sig_tmp, exist_ok=True)
    test_signals(spawn, base_env, home, sig_tmp, script)
    print("BENCH failure paths: git timeout, sqlite lock, bad JSON, truncated "
          "file, stdin EOF, TERM/HUP/INT all clean")


def _run_installer(ig, wren_copy, args, env, wren_python=None, timeout=20,
                   cwd=None):
    e = dict(env)
    e.pop("WREN_PYTHON", None)
    if wren_python is not None:
        e["WREN_PYTHON"] = wren_python
    p = ig.spawn(["bash", wren_copy] + list(args), e, cwd=cwd)
    timed_out = False
    out = b""
    err = b""
    try:
        out, err = p.communicate(input=b"", timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(os.getpgid(p.pid), signal.SIGKILL)
        except Exception:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except Exception:
                pass
        try:
            out, err = p.communicate(timeout=3)
        except Exception:
            pass
    finally:
        try:
            if p.stdin is not None:
                p.stdin.close()
        except Exception:
            pass
    return p.returncode, out.decode("utf-8", "replace"), \
        err.decode("utf-8", "replace"), timed_out


def test_install(spawn, base_env, home, tmp, script):
    wren_dir = os.path.join(tmp, "installer-src")
    shutil.copytree(os.path.join(ROOT, "zoo-scripts", "wren"), wren_dir,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    wren_copy = os.path.join(wren_dir, "wren")
    ig = Guard(wren_copy)
    prefix = os.path.join(tmp, "prefix")

    def env_for(ch, extra_path=None):
        e = dict(base_env)
        e["CODEX_HOME"] = ch
        e["PREFIX"] = prefix
        if extra_path:
            e["PATH"] = extra_path + os.pathsep + e.get("PATH", "")
        return e

    def call(ch, args, wren_python=None, extra_path=None):
        rc, out, err, to = _run_installer(
            ig, wren_copy, args, env_for(ch, extra_path), wren_python)
        assert not to, "installer timed out: %r" % (args,)
        return rc, out, err

    # 1) fresh install (auto, no shim) -> bare payload command, no args;
    #    idempotent; uninstall cleans payload/sidecar and removes our tables
    ch = os.path.join(tmp, "ch-fresh")
    os.makedirs(ch)
    rc, out, err = call(ch, ["install", "codex"], "auto")
    assert rc == 0, (rc, out, err)
    payload = os.path.join(ch, "wren-codex.py")
    cfg = os.path.join(ch, "config.toml")
    sidecar = os.path.join(ch, ".wren-codex-state.json")
    assert os.path.isfile(payload) and os.access(payload, os.X_OK)
    text = open(cfg, encoding="utf-8").read()
    assert "[features]" in text and "tui_extensions_statusline = true" in text
    assert '[tui]' in text and \
        'status_line_provider = {server="wren-statusline",tool="statusline"}' in text
    assert "[mcp_servers.wren-statusline]" in text
    assert ('command = "%s"' % payload) in text
    assert "args =" not in text, "auto without shim must omit args"
    assert not os.path.exists(cfg + ".wren-bak"), "no backup when no config existed"
    st = json.load(open(sidecar, encoding="utf-8"))
    assert st["schema"] == 1
    assert st["command"] == payload and st["args"] is None
    assert st["payload_sha256"] == hashlib.sha256(open(payload, "rb").read()).hexdigest()
    before = open(cfg, "rb").read()
    rc, out, err = call(ch, ["install", "codex"], "auto")
    assert rc == 0 and open(cfg, "rb").read() == before, "reinstall not byte-identical"
    rc, out, err = call(ch, ["uninstall", "codex"])
    assert rc == 0, (rc, out, err)
    assert not os.path.exists(payload) and not os.path.exists(sidecar)
    assert not os.path.exists(cfg + ".wren-bak")
    leftover = open(cfg, encoding="utf-8").read()
    for needle in ("[features]", "[tui]", "wren-statusline", "tui_extensions_statusline"):
        assert needle not in leftover, "uninstall left %r: %r" % (needle, leftover)

    # 2) existing tables + CRLF + comments + >40 lines: merge without duplicate
    #    headers, preserve bytes/EOL, backup once, idempotent, exact restore
    ch = os.path.join(tmp, "ch-merge")
    os.makedirs(ch)
    cfg = os.path.join(ch, "config.toml")
    orig_lines = ["# comment line %d" % i for i in range(55)]
    orig_lines += [
        "[features]",
        "tui_extensions_statusline = false",
        "other_feature = true",
        "",
        "[tui]",
        'status_line_provider = {server="old", tool="old"}',
        'theme = "dark"',
        "",
        "[mcp_servers]",
        'note = "keep-me"',
        "",
        "[mcp_servers.other]",
        'command = "other-tool"',
        "",
    ]
    orig = ("\r\n".join(orig_lines) + "\r\n").encode("utf-8")
    open(cfg, "wb").write(orig)
    rc, out, err = call(ch, ["install", "codex"], "off")
    assert rc == 0, (rc, out, err)
    raw = open(cfg, "rb").read()
    merged = raw.decode("utf-8")
    assert merged.count("[features]") == 1
    assert merged.count("[tui]") == 1
    assert merged.count("[mcp_servers.wren-statusline]") == 1
    assert merged.count("[mcp_servers]") == 1
    assert 'note = "keep-me"' in merged
    assert "tui_extensions_statusline = true" in merged
    assert "other_feature = true" in merged
    assert 'theme = "dark"' in merged
    assert 'command = "other-tool"' in merged
    assert "comment line 0" in merged and "comment line 54" in merged
    assert "\r\n" in merged and merged.count("\n") == merged.count("\r\n"), \
        "CRLF was not preserved"
    payload = os.path.join(ch, "wren-codex.py")
    assert "args =" not in merged
    assert ('command = "%s"' % payload) in merged
    assert open(cfg + ".wren-bak", "rb").read() == orig
    assert open(cfg, "rb").read().count(b"\r\n") >= 60
    before = open(cfg, "rb").read()
    sc_before = open(os.path.join(ch, ".wren-codex-state.json"), "rb").read()
    rc, out, err = call(ch, ["install", "codex"], "off")
    assert rc == 0
    assert open(cfg, "rb").read() == before, "second install changed bytes"
    assert open(os.path.join(ch, ".wren-codex-state.json"), "rb").read() == sc_before
    rc, out, err = call(ch, ["uninstall", "codex"])
    assert rc == 0, (rc, out, err)
    assert open(cfg, "rb").read() == orig, "uninstall did not restore original bytes"
    assert not os.path.exists(payload) and not os.path.exists(cfg + ".wren-bak")

    # 3) duplicate keys -> check fails, zero side effects
    ch = os.path.join(tmp, "ch-dup")
    os.makedirs(ch)
    cfg = os.path.join(ch, "config.toml")
    dup = "[features]\ntui_extensions_statusline = false\ntui_extensions_statusline = true\n"
    open(cfg, "w", encoding="utf-8").write(dup)
    rc, out, err = call(ch, ["install", "codex"], "auto")
    assert rc == 1, (rc, out, err)
    assert open(cfg, encoding="utf-8").read() == dup
    assert os.listdir(ch) == ["config.toml"], "duplicate config left side effects: %r" % os.listdir(ch)

    # 4) corrupt TOML -> error, zero side effects (no payload/sidecar/backup/probe)
    ch = os.path.join(tmp, "ch-bad")
    os.makedirs(ch)
    cfg = os.path.join(ch, "config.toml")
    bad = '[features\ntui_extensions_statusline = true\ncommand = "unterminated\n'
    open(cfg, "w", encoding="utf-8").write(bad)
    rc, out, err = call(ch, ["install", "codex"], "auto")
    assert rc == 1, (rc, out, err)
    assert open(cfg, encoding="utf-8").read() == bad
    assert os.listdir(ch) == ["config.toml"], "corrupt config left side effects: %r" % os.listdir(ch)

    # 5) fake shim + auto -> command+args ([-u, payload])
    ch = os.path.join(tmp, "ch-shim")
    os.makedirs(ch)
    fakebin = os.path.join(tmp, "fakebin")
    os.makedirs(fakebin)
    shim = os.path.join(fakebin, "python3")
    _write_exec(shim, "#!/bin/sh\nexec %s \"$@\"\n" % shlex.quote(sys.executable))
    rc, out, err = call(ch, ["install", "codex"], "auto", extra_path=fakebin)
    assert rc == 0, (rc, out, err)
    cfg = os.path.join(ch, "config.toml")
    payload = os.path.join(ch, "wren-codex.py")
    text = open(cfg, encoding="utf-8").read()
    assert ('command = "%s"' % payload) not in text, "auto with shim wrote bare payload"
    assert ('"-u", "%s"' % payload) in text, text
    st = json.load(open(os.path.join(ch, ".wren-codex-state.json"),
                        encoding="utf-8"))
    assert isinstance(st["args"], list) and st["args"][0] == "-u" and st["args"][1] == payload
    assert st["command"] != payload
    rc, out, err = call(ch, ["install", "codex"], "auto", extra_path=fakebin)
    assert rc == 0
    rc, out, err = call(ch, ["uninstall", "codex"])
    assert rc == 0

    # 6) explicit absolute path: valid -> command+args; invalid sanity -> warn and
    #    fall back to auto (with a shim present -> command+args, not bare)
    ch = os.path.join(tmp, "ch-abs")
    os.makedirs(ch)
    rc, out, err = call(ch, ["install", "codex"], sys.executable)
    assert rc == 0, (rc, out, err)
    text = open(os.path.join(ch, "config.toml"), encoding="utf-8").read()
    assert ('command = "%s"' % sys.executable) in text, text
    assert '"%s"' % os.path.join(ch, "wren-codex.py") in text
    rc, out, err = call(ch, ["uninstall", "codex"])
    assert rc == 0
    ch = os.path.join(tmp, "ch-badpy")
    os.makedirs(ch)
    badpy = os.path.join(tmp, "badpython")
    _write_exec(badpy, "#!/bin/sh\nexit 1\n")
    rc, out, err = call(ch, ["install", "codex"], badpy, extra_path=fakebin)
    assert rc == 0, (rc, out, err)
    assert "不可用" in err and "WREN_PYTHON" in err, "missing fallback warning: %r" % err
    st = json.load(open(os.path.join(ch, ".wren-codex-state.json"),
                        encoding="utf-8"))
    assert isinstance(st["args"], list) and st["args"][0] == "-u", \
        "invalid absolute path did not fall back to auto/shim: %r" % st
    rc, out, err = call(ch, ["uninstall", "codex"])
    assert rc == 0

    # 7) user-modified provider/MCP kept; feature restored only if still ours
    ch = os.path.join(tmp, "ch-user")
    os.makedirs(ch)
    cfg = os.path.join(ch, "config.toml")
    open(cfg, "w", encoding="utf-8").write(
        "[features]\ntui_extensions_statusline = false\n"
        '[tui]\nstatus_line_provider = {server="old", tool="old"}\n')
    rc, out, err = call(ch, ["install", "codex"], "off")
    assert rc == 0, (rc, out, err)
    text = open(cfg, encoding="utf-8").read()
    text = text.replace('{server="wren-statusline",tool="statusline"}',
                        '{server="user", tool="x"}')
    text = text.replace('command = "%s"' % os.path.join(ch, "wren-codex.py"),
                        'command = "/user/custom"')
    open(cfg, "w", encoding="utf-8").write(text)
    rc, out, err = call(ch, ["uninstall", "codex"])
    assert rc == 0, (rc, out, err)
    after = open(cfg, encoding="utf-8").read()
    assert '{server="user", tool="x"}' in after, after
    assert 'command = "/user/custom"' in after, after
    assert "tui_extensions_statusline = false" in after, after

    # feature changed by user from installed true -> not restored
    ch = os.path.join(tmp, "ch-user-feat")
    os.makedirs(ch)
    cfg = os.path.join(ch, "config.toml")
    open(cfg, "w", encoding="utf-8").write(
        "[features]\ntui_extensions_statusline = true\n")
    rc, out, err = call(ch, ["install", "codex"], "off")
    assert rc == 0
    text = open(cfg, encoding="utf-8").read().replace(
        "tui_extensions_statusline = true", "tui_extensions_statusline = false")
    open(cfg, "w", encoding="utf-8").write(text)
    rc, out, err = call(ch, ["uninstall", "codex"])
    assert rc == 0
    assert "tui_extensions_statusline = false" in open(cfg, encoding="utf-8").read()

    # 8) corrupt / missing / unknown sidecar -> conservative, keeps config+payload
    for variant in ("corrupt", "missing", "unknown"):
        ch = os.path.join(tmp, "ch-cons-" + variant)
        os.makedirs(ch)
        open(os.path.join(ch, "config.toml"), "w", encoding="utf-8").write(
            "# user config\n")
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        sc = os.path.join(ch, ".wren-codex-state.json")
        cfg = os.path.join(ch, "config.toml")
        payload = os.path.join(ch, "wren-codex.py")
        if variant == "corrupt":
            open(sc, "w", encoding="utf-8").write("{not json")
        elif variant == "missing":
            os.unlink(sc)
        else:
            open(sc, "w", encoding="utf-8").write(json.dumps({"schema": 999}))
        before_cfg = open(cfg, encoding="utf-8").read()
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert os.path.isfile(payload), "%s: payload removed conservatively?" % variant
        assert open(cfg, encoding="utf-8").read() == before_cfg, \
            "%s: config changed conservatively?" % variant
        assert "[mcp_servers.wren-statusline]" in before_cfg
        assert "tui_extensions_statusline = true" in before_cfg

    # 9) symlinked config: link preserved, target edited and restored
    ch = os.path.join(tmp, "ch-sym")
    os.makedirs(ch)
    realdir = os.path.join(ch, "real")
    os.makedirs(realdir)
    real_cfg = os.path.join(realdir, "config.toml")
    orig_sym = "[features]\ntui_extensions_statusline = false\n"
    open(real_cfg, "w", encoding="utf-8").write(orig_sym)
    cfg = os.path.join(ch, "config.toml")
    os.symlink(real_cfg, cfg)
    rc, out, err = call(ch, ["install", "codex"], "off")
    assert rc == 0, (rc, out, err)
    assert os.path.islink(cfg), "config symlink was replaced by a regular file"
    assert "tui_extensions_statusline = true" in open(real_cfg, encoding="utf-8").read()
    rc, out, err = call(ch, ["uninstall", "codex"])
    assert rc == 0, (rc, out, err)
    assert os.path.islink(cfg)
    assert open(real_cfg, encoding="utf-8").read() == orig_sym, \
        "symlink target not restored"

    # ---- C7-2: interpreter switch resyncs sidecar; same interpreter stable ----
    c72_fail = []
    try:
        ch = os.path.join(tmp, "ch-c7-switch")
        os.makedirs(ch)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        rc, out, err = call(ch, ["install", "codex"], sys.executable)
        assert rc == 0, (rc, out, err)
        cfg = os.path.join(ch, "config.toml")
        side = os.path.join(ch, ".wren-codex-state.json")
        payload = os.path.join(ch, "wren-codex.py")
        text = open(cfg, encoding="utf-8").read()
        assert ('command = "%s"' % sys.executable) in text, \
            "C7-2a absolute install did not rewrite command: %r" % text
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        after = open(cfg, encoding="utf-8").read() if os.path.exists(cfg) else ""
        assert "wren-statusline" not in after and "wren-codex.py" not in after, \
            "C7-2a uninstall left dangling MCP config: %r" % after
        assert not os.path.exists(payload) and not os.path.exists(side), \
            "C7-2a payload/sidecar not removed"
    except AssertionError as exc:
        c72_fail.append(str(exc))
    try:
        ch = os.path.join(tmp, "ch-c7-same")
        os.makedirs(ch)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        sc = os.path.join(ch, ".wren-codex-state.json")
        cfg = os.path.join(ch, "config.toml")
        sc_before = open(sc, "rb").read()
        cfg_before = open(cfg, "rb").read()
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        assert open(sc, "rb").read() == sc_before, \
            "C7-2b same-interpreter reinstall changed sidecar bytes"
        assert open(cfg, "rb").read() == cfg_before, \
            "C7-2b same-interpreter reinstall changed config bytes"
    except AssertionError as exc:
        c72_fail.append(str(exc))
    assert not c72_fail, " | ".join(c72_fail)

    # ---- C10 B1-B4 regression assertions ----
    c10_fail = []
    # B1a: foreign same-name server restored byte-for-byte on uninstall
    try:
        ch = os.path.join(tmp, "c10-b1-foreign")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        orig = ("# top comment\n"
                "[features]\n"
                "tui_extensions_statusline = false\n"
                "\n"
                "[mcp_servers.wren-statusline]\n"
                'command = "/opt/wrapper"\n'
                'args = ["--real", "/some/path"]\n'
                'keep = "yes"\n'
                "\n"
                "[mcp_servers.wren-statusline.env]\n"
                'API_KEY = "x"\n')
        open(cfg, "w", encoding="utf-8").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        st = json.load(open(os.path.join(ch, ".wren-codex-state.json"),
                            encoding="utf-8"))
        assert st.get("mcp_command_original") is not None and \
            st.get("mcp_args_original") is not None, \
            "B1a foreign command/args not recorded: %r" % (st,)
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == orig.encode("utf-8"), \
            "B1a foreign server not restored byte-for-byte: %r" % open(cfg).read()
    except AssertionError as exc:
        c10_fail.append(str(exc))
    # B1c: per-key restore keeps unknown keys added/modified after install
    try:
        ch = os.path.join(tmp, "c10-b1-foreign-keys")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        orig = ("[mcp_servers.wren-statusline]\n"
                'command = "/opt/wrapper"\n'
                'args = ["--real", "/some/path"]\n'
                'keep = "yes"\n')
        open(cfg, "w", encoding="utf-8").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        text = open(cfg, encoding="utf-8").read()
        text = text.replace('keep = "yes"', 'keep = "changed"\nadded = 7')
        assert "added = 7" in text, text
        open(cfg, "w", encoding="utf-8").write(text)
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        after = open(cfg, encoding="utf-8").read()
        assert 'command = "/opt/wrapper"' in after, after
        assert 'args = ["--real", "/some/path"]' in after, after
        assert 'keep = "changed"' in after and "added = 7" in after, \
            "B1c unknown keys wiped by block restore: %r" % after
    except AssertionError as exc:
        c10_fail.append(str(exc))
    # B1b: old install with lost sidecar is treated as ours (no residue)
    try:
        ch = os.path.join(tmp, "c10-b1-lost")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        payload = os.path.join(ch, "wren-codex.py")
        open(cfg, "w", encoding="utf-8").write(
            "[mcp_servers.wren-statusline]\ncommand = \"%s\"\n" % payload)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        st = json.load(open(os.path.join(ch, ".wren-codex-state.json"),
                            encoding="utf-8"))
        assert st.get("mcp_command_original") is None and \
            st.get("mcp_args_original") is None, \
            "B1b lost-sidecar old install misclassified: %r" % (st,)
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        after = open(cfg, encoding="utf-8").read()
        assert "wren" not in after and "status_line_provider" not in after \
            and "tui_extensions_statusline" not in after, \
            "B1b uninstall left residue: %r" % after
        assert not os.path.exists(payload) and \
            not os.path.exists(os.path.join(ch, ".wren-codex-state.json"))
    except AssertionError as exc:
        c10_fail.append(str(exc))
    # B2: root-level dotted keys for tui/features/mcp_servers are rejected
    try:
        dot_cases = [
            'tui.status_line_provider = {server="x",tool="y"}',
            "features.tui_extensions_statusline = true",
            'mcp_servers.wren-statusline.command = "/x"',
        ]
        for i, line in enumerate(dot_cases):
            ch = os.path.join(tmp, "c10-b2-dot-%d" % i)
            os.makedirs(ch)
            cfg = os.path.join(ch, "config.toml")
            body = line + "\n[features]\ntui_extensions_statusline = false\n"
            open(cfg, "w", encoding="utf-8").write(body)
            rc, out, err = call(ch, ["install", "codex"], "off")
            assert rc == 1, "B2 dotted key accepted: %r rc=%r" % (line, rc)
            assert line.split(".")[0] in err and "table header" in err, \
                "B2 error lacks key/header hint: %r" % err
            assert open(cfg, encoding="utf-8").read() == body, \
                "B2 dotted config changed"
            assert os.listdir(ch) == ["config.toml"], \
                "B2 dotted config left side effects: %r" % os.listdir(ch)
    except AssertionError as exc:
        c10_fail.append(str(exc))
    # B3: original file without trailing newline restores without one
    try:
        ch = os.path.join(tmp, "c10-b3-nonl")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        orig = b"[features]\ntui_extensions_statusline = false\n[other]\nx = 1"
        open(cfg, "wb").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == orig, \
            "B3 trailing newline changed: %r" % open(cfg, "rb").read()
    except AssertionError as exc:
        c10_fail.append(str(exc))
    # B4: newly created codex config.toml is 0600
    try:
        ch = os.path.join(tmp, "c10-b4-mode")
        os.makedirs(ch)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        mode = os.stat(os.path.join(ch, "config.toml")).st_mode & 0o777
        assert mode == 0o600, "B4 new config mode=%o expected 600" % mode
    except AssertionError as exc:
        c10_fail.append(str(exc))
    assert not c10_fail, "C10 install failures: " + " | ".join(c10_fail)

    # ---- C11: env_vars merge/restore + old schema-1 upgrade ----
    import ast as _ast
    c11_fail = []

    def _c11_env_val(text):
        m = re.search(r'env_vars\s*=\s*(\[[^\]]*\])', text, re.S)
        assert m is not None, "env_vars missing in %r" % text
        return _ast.literal_eval(m.group(1))

    def _c11_env_case(name, fn):
        try:
            fn()
        except AssertionError as exc:
            c11_fail.append("%s: %s" % (name, exc))

    def _c11_env_fresh():
        ch = os.path.join(tmp, "c11-env-fresh")
        os.makedirs(ch)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        cfg = os.path.join(ch, "config.toml")
        sc = os.path.join(ch, ".wren-codex-state.json")
        text = open(cfg, encoding="utf-8").read()
        assert _c11_env_val(text) == ["HERDR_SOCKET_PATH", "HERDR_BIN_PATH", "HERDR_SESSION", "XDG_CONFIG_HOME"], text
        st = json.load(open(sc, encoding="utf-8"))
        assert "env_vars_original" in st and st["env_vars_original"] is None, st
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        after = open(cfg, encoding="utf-8").read() if os.path.exists(cfg) else ""
        assert "env_vars" not in after and "wren-statusline" not in after, after

    def _c11_env_existing():
        ch = os.path.join(tmp, "c11-env-existing")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        orig = ("# top\n"
                "[features]\n"
                "tui_extensions_statusline = false\n"
                "\n"
                "[mcp_servers.wren-statusline]\n"
                'env_vars = ["KEEP", "OTHER",]\n'
                "\n"
                "[other]\n"
                "x = 1\n")
        open(cfg, "w", encoding="utf-8").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        text = open(cfg, encoding="utf-8").read()
        assert _c11_env_val(text) == [
            "KEEP", "OTHER", "HERDR_SOCKET_PATH", "HERDR_BIN_PATH",
            "HERDR_SESSION", "XDG_CONFIG_HOME"], text
        sc = os.path.join(ch, ".wren-codex-state.json")
        st = json.load(open(sc, encoding="utf-8"))
        assert st.get("env_vars_original") == 'env_vars = ["KEEP", "OTHER",]\n', st
        before = open(cfg, "rb").read()
        sc_before = open(sc, "rb").read()
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == before, "env_vars reinstall changed config"
        assert open(sc, "rb").read() == sc_before, "env_vars reinstall changed sidecar"
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == orig.encode("utf-8"), \
            "env_vars uninstall not byte-exact: %r" % open(cfg).read()

    def _c11_env_single():
        ch = os.path.join(tmp, "c11-env-single")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        orig = ("[mcp_servers.wren-statusline]\n"
                "env_vars = [\n"
                "  'SINGLE_A',\n"
                "  'SINGLE_B',\n"
                "]\n")
        open(cfg, "w", encoding="utf-8").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        text = open(cfg, encoding="utf-8").read()
        assert _c11_env_val(text) == [
            "SINGLE_A", "SINGLE_B", "HERDR_SOCKET_PATH", "HERDR_BIN_PATH",
            "HERDR_SESSION", "XDG_CONFIG_HOME"], text
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == orig.encode("utf-8"), \
            "single-quoted env_vars not restored: %r" % open(cfg).read()

    def _c11_env_reject():
        bads = ['env_vars = ["A", 1]', 'env_vars = ["A" "B"]',
                'env_vars = "A"']
        for i, bad in enumerate(bads):
            ch = os.path.join(tmp, "c11-env-bad-%d" % i)
            os.makedirs(ch)
            cfg = os.path.join(ch, "config.toml")
            body = ("[features]\ntui_extensions_statusline = false\n"
                    "[mcp_servers.wren-statusline]\n" + bad + "\n")
            open(cfg, "w", encoding="utf-8").write(body)
            rc, out, err = call(ch, ["install", "codex"], "off")
            assert rc == 1, "bad env_vars accepted: %r rc=%r" % (bad, rc)
            assert "refusing to touch it" in err, err
            assert open(cfg, encoding="utf-8").read() == body, \
                "bad env_vars changed config"
            assert os.listdir(ch) == ["config.toml"], \
                "bad env_vars left side effects: %r" % os.listdir(ch)

    def _c11_env_upgrade():
        ch = os.path.join(tmp, "c11-env-upgrade")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        orig = ("# top\n"
                "[features]\n"
                "tui_extensions_statusline = false\n"
                "\n"
                "[tui]\n"
                'status_line_provider = {server="old",tool="old"}\n'
                "\n"
                "[mcp_servers.wren-statusline]\n"
                'env_vars = ["USER_A", "USER_B",]\n')
        open(cfg, "w", encoding="utf-8").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        sc = os.path.join(ch, ".wren-codex-state.json")
        st = json.load(open(sc, encoding="utf-8"))
        assert "env_vars_original" in st, "new sidecar missing env_vars_original"
        del st["env_vars_original"]
        open(sc, "w", encoding="utf-8").write(json.dumps(st))
        cur = open(cfg, encoding="utf-8").read()
        reverted = re.sub(r'env_vars\s*=\s*\[[^\]]*\]',
                          'env_vars = ["USER_A", "USER_B",]', cur, count=1)
        open(cfg, "w", encoding="utf-8").write(reverted)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        st2 = json.load(open(sc, encoding="utf-8"))
        assert st2.get("env_vars_original") == \
            'env_vars = ["USER_A", "USER_B",]\n', st2
        merged = open(cfg, encoding="utf-8").read()
        assert _c11_env_val(merged) == [
            "USER_A", "USER_B", "HERDR_SOCKET_PATH", "HERDR_BIN_PATH",
            "HERDR_SESSION", "XDG_CONFIG_HOME"], merged
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == orig.encode("utf-8"), \
            "old-sidecar upgrade uninstall not byte-exact: %r" % open(cfg).read()

    def _c11_env_user_change():
        ch = os.path.join(tmp, "c11-env-userchange")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        orig = ("[mcp_servers.wren-statusline]\n"
                'env_vars = ["USER_A",]\n')
        open(cfg, "w", encoding="utf-8").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        text = open(cfg, encoding="utf-8").read()
        text2 = text.replace(
            '["USER_A", "HERDR_SOCKET_PATH", "HERDR_BIN_PATH", '
            '"HERDR_SESSION", "XDG_CONFIG_HOME"]',
            '["USER_A", "HERDR_SOCKET_PATH", "HERDR_BIN_PATH", '
            '"HERDR_SESSION", "XDG_CONFIG_HOME", "USER_NEW"]')
        assert text2 != text, text
        open(cfg, "w", encoding="utf-8").write(text2)
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        after = open(cfg, encoding="utf-8").read()
        assert "USER_NEW" in after and "HERDR_SOCKET_PATH" in after, after

    _c11_env_case("fresh", _c11_env_fresh)
    _c11_env_case("existing", _c11_env_existing)
    _c11_env_case("single", _c11_env_single)
    _c11_env_case("reject", _c11_env_reject)
    _c11_env_case("upgrade", _c11_env_upgrade)
    _c11_env_case("userchange", _c11_env_user_change)
    assert not c11_fail, "C11 install failures: " + " | ".join(c11_fail)

    # ---- C12a: installer fixes (zero 0.1-0.3, B1, B2, B4, B5) ----
    c12a_fail = []

    def _c12a_case(name, fn):
        try:
            fn()
        except AssertionError as exc:
            c12a_fail.append("%s: %s" % (name, exc))

    def _c12a_zero01():
        ch = os.path.join(tmp, "c12a-z01")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        orig = ('[mcp_servers.wren-statusline]\n'
                'command = "/opt/wrapper"\n'
                'keep = "yes"')
        open(cfg, "w", encoding="utf-8").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        st = json.load(open(os.path.join(ch, ".wren-codex-state.json"),
                            encoding="utf-8"))
        assert "mcp_block_original" not in st, st
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == orig.encode("utf-8"), \
            "zero 0.1 no-trailing-newline restore failed: %r" % open(cfg).read()

        ch2 = os.path.join(tmp, "c12a-z01b")
        os.makedirs(ch2)
        cfg2 = os.path.join(ch2, "config.toml")
        orig2 = ("[features]\n"
                 "tui_extensions_statusline = false\n"
                 "\n"
                 "[tui]\n"
                 'status_line_provider = {server="old",tool="old"}\n'
                 "\n"
                 "[mcp_servers.wren-statusline]\n"
                 'command = "/opt/wrapper"\n'
                 'args = ["--real"]\n')
        open(cfg2, "w", encoding="utf-8").write(orig2)
        rc, out, err = call(ch2, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        open(cfg2, "a", encoding="utf-8").write("user_added = 42\n")
        sc2 = os.path.join(ch2, ".wren-codex-state.json")
        st2 = json.load(open(sc2, encoding="utf-8"))
        st2["mcp_block_original"] = (
            '[mcp_servers.wren-statusline]\ncommand = "BOGUS"\n')
        open(sc2, "w", encoding="utf-8").write(json.dumps(st2))
        rc, out, err = call(ch2, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        after = open(cfg2, encoding="utf-8").read()
        assert 'command = "/opt/wrapper"' in after, after
        assert 'args = ["--real"]' in after, after
        assert "user_added = 42" in after, \
            "zero 0.1 per-key restore dropped user key: %r" % after
        assert "BOGUS" not in after, \
            "zero 0.1 old mcp_block_original was not ignored: %r" % after

    def _c12a_zero02():
        ch = os.path.join(tmp, "c12a-z02")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        payload = os.path.join(ch, "wren-codex.py")
        orig = ("[mcp_servers.wren-statusline]\n"
                'command = "/opt/my-wrapper"\n'
                'args = ["--audit", "%s"]\n' % payload)
        open(cfg, "w", encoding="utf-8").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        st = json.load(open(os.path.join(ch, ".wren-codex-state.json"),
                            encoding="utf-8"))
        assert st.get("mcp_command_original") is not None and \
            st.get("mcp_args_original") is not None, \
            "zero 0.2 wrapper with payload arg misclassified: %r" % (st,)
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == orig.encode("utf-8"), \
            "zero 0.2 wrapper not restored: %r" % open(cfg).read()

        # Old install forms (bare payload or ["-u", payload]) stay ours.
        ch2 = os.path.join(tmp, "c12a-z02b")
        os.makedirs(ch2)
        cfg2 = os.path.join(ch2, "config.toml")
        p2 = os.path.join(ch2, "wren-codex.py")
        open(cfg2, "w", encoding="utf-8").write(
            "[mcp_servers.wren-statusline]\n"
            'command = "/usr/bin/python3"\n'
            'args = ["-u", "%s"]\n' % p2)
        rc, out, err = call(ch2, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        rc, out, err = call(ch2, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert "wren-statusline" not in open(cfg2, encoding="utf-8").read(), \
            "zero 0.2 old [-u, payload] install left residue"

    def _c12a_zero03():
        bads = [
            '[mcp_servers]\nwren-statusline.command = "/x"\n',
            '[tui]\nstatus_line_provider.x = 1\n',
            '[features]\ntui_extensions_statusline.x = 1\n',
        ]
        for i, body in enumerate(bads):
            ch = os.path.join(tmp, "c12a-z03-%d" % i)
            os.makedirs(ch)
            cfg = os.path.join(ch, "config.toml")
            open(cfg, "w", encoding="utf-8").write(body)
            rc, out, err = call(ch, ["install", "codex"], "off")
            assert rc == 1, "zero 0.3 accepted: %r rc=%r" % (body, rc)
            assert "dotted key" in err and "table header" in err, err
            assert open(cfg, encoding="utf-8").read() == body, \
                "zero 0.3 changed config"
            assert os.listdir(ch) == ["config.toml"], \
                "zero 0.3 side effects: %r" % os.listdir(ch)

    def _c12a_b1():
        ch = os.path.join(tmp, "c12a-b1a")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        orig = '["mcp_servers.wren-statusline"]\nx = 1\n'
        open(cfg, "w", encoding="utf-8").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        text = open(cfg, encoding="utf-8").read()
        assert '["mcp_servers.wren-statusline"]' in text and \
            "[mcp_servers.wren-statusline]" in text and "x = 1" in text, text
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == orig.encode("utf-8"), \
            "B1 quoted table restore failed: %r" % open(cfg).read()

        ch2 = os.path.join(tmp, "c12a-b1b")
        os.makedirs(ch2)
        cfg2 = os.path.join(ch2, "config.toml")
        orig2 = '[mcp_servers."a.b"]\nx=1\n[mcp_servers.a.b]\ny=2\n'
        open(cfg2, "w", encoding="utf-8").write(orig2)
        rc, out, err = call(ch2, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        rc, out, err = call(ch2, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert open(cfg2, "rb").read() == orig2.encode("utf-8"), \
            "B1 dot collision restore failed: %r" % open(cfg2).read()

    def _c12a_b2():
        ch = os.path.join(tmp, "c12a-b2-ro")
        rw = os.path.join(tmp, "c12a-b2-rw")
        os.makedirs(ch)
        os.makedirs(rw)
        real_cfg = os.path.join(rw, "config.toml")
        open(real_cfg, "w", encoding="utf-8").write("[features]\n")
        os.symlink(real_cfg, os.path.join(ch, "config.toml"))
        env = env_for(ch)
        dirs = {
            "CLAUDE_CONFIG_DIR": os.path.join(tmp, "c12a-b2-claude"),
            "CLAUDE_SETTINGS": os.path.join(tmp, "c12a-b2-claude",
                                            "settings.json"),
            "PI_EXT_DIR": os.path.join(tmp, "c12a-b2-pi"),
            "QODER_CONFIG_DIR": os.path.join(tmp, "c12a-b2-qoder"),
            "QODER_SETTINGS": os.path.join(tmp, "c12a-b2-qoder",
                                           "settings.json"),
            "AGY_CONFIG_DIR": os.path.join(tmp, "c12a-b2-agy"),
            "AGY_SETTINGS": os.path.join(tmp, "c12a-b2-agy", "settings.json"),
            "OPENCODE_CONFIG_DIR": os.path.join(tmp, "c12a-b2-oc"),
            "OPENCODE_TUI_CONFIG": os.path.join(tmp, "c12a-b2-oc",
                                                "tui.json"),
        }
        env.update(dirs)
        os.chmod(ch, 0o555)
        try:
            rc, out, err, to = _run_installer(
                ig, wren_copy, ["install", "all"], env, "off")
        finally:
            os.chmod(ch, 0o755)
        assert not to and rc == 1, (rc, out, err)
        assert "cannot write" in err, err
        assert not os.path.exists(
            os.path.join(dirs["CLAUDE_CONFIG_DIR"], "wren-cc")), \
            "B2 half-installed cc payload before codex payload dir probe"

    def _c12a_b4():
        work = os.path.join(tmp, "c12a-b4-work")
        os.makedirs(work)
        env = env_for(os.path.join(work, "unused"))
        env["CODEX_HOME"] = "./mycodex/"
        rc, out, err, to = _run_installer(
            ig, wren_copy, ["install", "codex"], env, "off", cwd=work)
        assert not to and rc == 0, (rc, out, err)
        payload = os.path.join(work, "mycodex", "wren-codex.py")
        cfg = os.path.join(work, "mycodex", "config.toml")
        assert os.path.isfile(payload), "B4 relative CODEX_HOME payload missing"
        text = open(cfg, encoding="utf-8").read()
        assert "/./" not in text and "//" not in text, \
            "B4 relative CODEX_HOME not normalized: %r" % text
        rc, out, err, to = _run_installer(
            ig, wren_copy, ["uninstall", "codex"], env, "off", cwd=work)
        assert not to and rc == 0, (rc, out, err)
        assert not os.path.exists(payload), "B4 uninstall left payload"

    def _c12a_b5():
        cases = [
            ("spaces", "[a . b]\nx . y = 1\n"),
            ("mlquote", 's = """hello""""\n'),
        ]
        for i, (name, orig) in enumerate(cases):
            ch = os.path.join(tmp, "c12a-b5-%d" % i)
            os.makedirs(ch)
            cfg = os.path.join(ch, "config.toml")
            open(cfg, "w", encoding="utf-8").write(orig)
            rc, out, err = call(ch, ["install", "codex"], "off")
            assert rc == 0, "B5 %s rejected: %r" % (name, err)
            rc, out, err = call(ch, ["uninstall", "codex"])
            assert rc == 0, (rc, out, err)
            assert open(cfg, "rb").read() == orig.encode("utf-8"), \
                "B5 %s restore failed: %r" % (name, open(cfg).read())
        ch = os.path.join(tmp, "c12a-b5-mlhash")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        orig = ('[tui]\n'
                'status_line_provider = """\n'
                'line1\n'
                'hello # not comment """\n')
        open(cfg, "w", encoding="utf-8").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        text = open(cfg, encoding="utf-8").read()
        assert "# not comment" not in text, \
            "B5 multiline # copied as comment: %r" % text
        assert 'status_line_provider = {server="wren-statusline",' in text, text
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == orig.encode("utf-8"), \
            "B5 multiline restore failed: %r" % open(cfg).read()

    _c12a_case("zero01", _c12a_zero01)
    _c12a_case("zero02", _c12a_zero02)
    _c12a_case("zero03", _c12a_zero03)
    _c12a_case("b1", _c12a_b1)
    _c12a_case("b2", _c12a_b2)
    _c12a_case("b4", _c12a_b4)
    _c12a_case("b5", _c12a_b5)
    assert not c12a_fail, "C12a install failures: " + " | ".join(c12a_fail)

    # ---- PR18: env_vars forwards HERDR_SESSION / XDG_CONFIG_HOME ----
    pr18_fail = []

    def _pr18_case(name, fn):
        try:
            fn()
        except AssertionError as exc:
            pr18_fail.append("%s: %s" % (name, exc))

    def _pr18_fake_herdr(name):
        base = os.path.join(tmp, "pr18-" + name)
        bindir = os.path.join(base, "bin")
        os.makedirs(bindir, exist_ok=True)
        counter = os.path.join(bindir, "calls.log")
        open(counter, "w").close()
        fake = os.path.join(bindir, "herdr")
        body = ("#!" + sys.executable + "\n"
                "import json, os, sys\n"
                "try:\n"
                "    open(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                "except Exception:\n"
                "    pass\n"
                "sock = os.environ.get('HERDR_SOCKET_PATH', '')\n"
                "try:\n"
                "    cfg = json.load(open(sock + '.json'))\n"
                "except Exception:\n"
                "    sys.exit(2)\n"
                "a = sys.argv[1:]\n"
                "if a[:2] == ['agent', 'list']:\n"
                "    sys.stdout.write(json.dumps(cfg.get('agent_list', {})))\n"
                "elif a[:2] == ['pane', 'layout']:\n"
                "    sys.stdout.write(json.dumps(cfg.get('pane_layout', {})))\n"
                "else:\n"
                "    sys.exit(2)\n") % counter
        open(fake, "w", encoding="utf-8").write(body)
        os.chmod(fake, 0o755)
        subprocess.run([fake, "warmup"],
                       env={"HERDR_SOCKET_PATH": "",
                            "PATH": os.environ.get("PATH", ""),
                            "HOME": base},
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=5)
        open(counter, "w").close()
        return fake, counter, bindir

    def _pr18_socket_cfg(sock, repo, ws, tab, pane):
        os.makedirs(os.path.dirname(sock), exist_ok=True)
        open(sock, "w").close()
        cfg = {
            "agent_list": {"id": "cli:agent:list", "result": {
                "type": "agent_list", "agents": [{
                    "agent": "codex", "cwd": repo, "foreground_cwd": repo,
                    "workspace_id": ws, "tab_id": tab, "pane_id": pane,
                    "terminal_title_stripped": "Alpha | Proj"}]}},
            "pane_layout": {"id": "cli:pane:layout", "result": {
                "type": "pane_layout", "layout": {"panes": [{
                    "pane_id": pane, "focused": True,
                    "rect": {"x": 0, "y": 0, "width": 140, "height": 24}}]}}}}
        with open(sock + ".json", "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)

    def _pr18_run_payload(ch, child_env, repo):
        init = json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                           "params": {"protocolVersion": "2025-06-18",
                                      "capabilities": {},
                                      "clientInfo": {"name": "pr18", "version": "1"}}})
        snap = {"thread": {"id": "tid-pr18", "name": "Alpha",
                           "workspace": {"cwd": repo},
                           "model": {"display_name": "Model"}}}
        req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "resources/read",
                          "params": {"uri": URI,
                                     "_meta": {STATE_META_KEY: snap}}})
        data = (init + "\n" + req + "\n").encode("utf-8")
        payload = os.path.join(ch, "wren-codex.py")
        p = ig.spawn([sys.executable, payload], child_env, cwd=repo)
        timed_out = False
        try:
            out, err = p.communicate(input=data, timeout=10)
        except subprocess.TimeoutExpired:
            timed_out = True
            ig.cleanup_proc(p)
            out, err = b"", b""
        finally:
            try:
                if p.stdin is not None:
                    p.stdin.close()
            except Exception:
                pass
        assert not timed_out, "PR18 payload timed out"
        lines = ["", ""]
        got_reply = False
        for line in out.decode("utf-8", "replace").splitlines():
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if obj.get("id") == 1:
                got_reply = True
                tree = json.loads(obj["result"]["contents"][0]["text"])
                for i, row in enumerate(tree["children"]):
                    lines[i] = "".join(row["children"][0]["children"])
        assert p.returncode == 0 and not err, (p.returncode, err)
        assert got_reply, "PR18 no resources/read reply"
        return lines

    def _pr18_env_case(name, setup_extra, expect_calls, expect_coord):
        ch = os.path.join(tmp, "pr18-env-" + name)
        os.makedirs(ch)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        names = _c11_env_val(open(os.path.join(ch, "config.toml"),
                                  encoding="utf-8").read())
        assert names == ["HERDR_SOCKET_PATH", "HERDR_BIN_PATH",
                         "HERDR_SESSION", "XDG_CONFIG_HOME"], names
        repo = os.path.join(tmp, "pr18-repo-" + name)
        os.makedirs(repo, exist_ok=True)
        home = os.path.join(tmp, "pr18-home-" + name)
        _pr18_socket_cfg(os.path.join(home, ".config", "herdr",
                                      "herdr.sock"),
                         repo, "wH", "wH:tH", "wH:pH")
        fake, counter, bindir = _pr18_fake_herdr(name)
        daemon = {
            "PATH": bindir + os.pathsep + os.environ.get("PATH", ""),
            "HOME": home,
            "CODEX_HOME": ch,
            "HERDR_SOCKET_PATH": "",
            "HERDR_BIN_PATH": fake,
            "HERDR_SESSION": "",
            "XDG_CONFIG_HOME": "",
        }
        setup_extra(daemon, tmp, repo, home)
        # Codex 0.180: clear inherited env, keep defaults + env_vars names.
        child = {k: daemon[k] for k in ("HOME", "PATH") if k in daemon}
        for n in names:
            if n in daemon:
                child[n] = daemon[n]
        lines = _pr18_run_payload(ch, child, repo)
        calls = _log_lines(counter)
        assert calls == expect_calls, \
            "PR18 %s calls=%d expected=%d env=%r" % (
                name, calls, expect_calls, sorted(child))
        if expect_coord:
            assert expect_coord in lines[0], (name, lines[0])
        else:
            assert "wH:tH:pH" not in lines[0] and "wX:tX:pX" not in lines[0], \
                (name, lines[0])

    def _pr18_session():
        def extra(daemon, _tmp, _repo, _home):
            daemon["HERDR_SESSION"] = "named"
        _pr18_env_case("session", extra, 0, None)

    def _pr18_xdg_empty():
        def extra(daemon, _tmp, _repo, _home):
            xdg = os.path.join(_tmp, "pr18-xdg-empty")
            os.makedirs(xdg, exist_ok=True)
            daemon["XDG_CONFIG_HOME"] = xdg
        _pr18_env_case("xdgempty", extra, 0, None)

    def _pr18_positive():
        _pr18_env_case("positive", lambda d, t, r, h: None, 2, "wH:tH:pH")

    def _pr18_xdg_priority():
        def extra(daemon, _tmp, repo, home):
            xdg = os.path.join(_tmp, "pr18-xdg-live")
            _pr18_socket_cfg(os.path.join(xdg, "herdr", "herdr.sock"),
                             repo, "wX", "wX:tX", "wX:pX")
            daemon["XDG_CONFIG_HOME"] = xdg
        _pr18_env_case("xdgprio", extra, 2, "wX:tX:pX")

    def _simulate_old_sidecar(ch):
        sc = os.path.join(ch, ".wren-codex-state.json")
        st = json.load(open(sc, encoding="utf-8"))
        st.pop("env_vars_version", None)
        open(sc, "w", encoding="utf-8").write(json.dumps(st))

    def _pr18_old_uninstall_empty():
        ch = os.path.join(tmp, "pr18-old-empty")
        os.makedirs(ch)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        cfg = os.path.join(ch, "config.toml")
        cur = open(cfg, encoding="utf-8").read()
        old = re.sub(r'env_vars\s*=\s*\[[^\]]*\]',
                     'env_vars = ["HERDR_SOCKET_PATH", "HERDR_BIN_PATH"]',
                     cur, count=1)
        assert old != cur, cur
        open(cfg, "w", encoding="utf-8").write(old)
        _simulate_old_sidecar(ch)
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        after = open(cfg, encoding="utf-8").read() if os.path.exists(cfg) else ""
        assert "env_vars" not in after and "wren-statusline" not in after, \
            "old sidecar uninstall left env_vars: %r" % after

    def _pr18_old_uninstall_orig():
        ch = os.path.join(tmp, "pr18-old-orig")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        orig = ("[mcp_servers.wren-statusline]\n"
                'env_vars = ["USER_A", "USER_B"]\n')
        open(cfg, "w", encoding="utf-8").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        cur = open(cfg, encoding="utf-8").read()
        old = re.sub(r'env_vars\s*=\s*\[[^\]]*\]',
                     'env_vars = ["USER_A", "USER_B", '
                     '"HERDR_SOCKET_PATH", "HERDR_BIN_PATH"]', cur, count=1)
        assert old != cur, cur
        open(cfg, "w", encoding="utf-8").write(old)
        _simulate_old_sidecar(ch)
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == orig.encode("utf-8"), \
            "old sidecar orig restore failed: %r" % open(cfg).read()

    def _pr18_old_reinstall_upgrade():
        ch = os.path.join(tmp, "pr18-old-upgrade")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        orig = ("[features]\n"
                "tui_extensions_statusline = false\n"
                "\n"
                "[mcp_servers.wren-statusline]\n"
                'env_vars = ["USER_A", "USER_B"]\n')
        open(cfg, "w", encoding="utf-8").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        cur = open(cfg, encoding="utf-8").read()
        old = re.sub(r'env_vars\s*=\s*\[[^\]]*\]',
                     'env_vars = ["USER_A", "USER_B", '
                     '"HERDR_SOCKET_PATH", "HERDR_BIN_PATH"]', cur, count=1)
        assert old != cur, cur
        open(cfg, "w", encoding="utf-8").write(old)
        _simulate_old_sidecar(ch)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        sc = os.path.join(ch, ".wren-codex-state.json")
        st = json.load(open(sc, encoding="utf-8"))
        assert st.get("env_vars_version") == 2, st
        assert _c11_env_val(open(cfg, encoding="utf-8").read()) == [
            "USER_A", "USER_B", "HERDR_SOCKET_PATH", "HERDR_BIN_PATH",
            "HERDR_SESSION", "XDG_CONFIG_HOME"]
        cfg_b = open(cfg, "rb").read()
        sc_b = open(sc, "rb").read()
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == cfg_b, "upgrade reinstall config changed"
        assert open(sc, "rb").read() == sc_b, "upgrade reinstall sidecar changed"
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == orig.encode("utf-8"), \
            "upgrade uninstall not byte-exact: %r" % open(cfg).read()

    def _pr18_new_user_removed():
        ch = os.path.join(tmp, "pr18-new-removed")
        os.makedirs(ch)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        cfg = os.path.join(ch, "config.toml")
        cur = open(cfg, encoding="utf-8").read()
        shrunk = cur.replace(
            '["HERDR_SOCKET_PATH", "HERDR_BIN_PATH", '
            '"HERDR_SESSION", "XDG_CONFIG_HOME"]',
            '["HERDR_SOCKET_PATH", "HERDR_BIN_PATH"]')
        assert shrunk != cur, cur
        open(cfg, "w", encoding="utf-8").write(shrunk)
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        after = open(cfg, encoding="utf-8").read()
        assert '["HERDR_SOCKET_PATH", "HERDR_BIN_PATH"]' in after, \
            "new-version user edit was deleted: %r" % after

    def _pr18_orig_overlap():
        ch = os.path.join(tmp, "pr18-overlap")
        os.makedirs(ch)
        cfg = os.path.join(ch, "config.toml")
        orig = ("[mcp_servers.wren-statusline]\n"
                'env_vars = ["XDG_CONFIG_HOME", "USER_A", "HERDR_BIN_PATH"]\n')
        open(cfg, "w", encoding="utf-8").write(orig)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        assert _c11_env_val(open(cfg, encoding="utf-8").read()) == [
            "XDG_CONFIG_HOME", "USER_A", "HERDR_BIN_PATH",
            "HERDR_SOCKET_PATH", "HERDR_SESSION"], open(cfg).read()
        rc, out, err = call(ch, ["uninstall", "codex"])
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == orig.encode("utf-8"), \
            "overlap restore failed: %r" % open(cfg).read()

    def _pr18_version_strict():
        illegal = [(True, 2), (1.0, 2), (None, 2), (2.0, 4),
                   (False, 4), (3, 4), ("2", 4)]
        for i, (ver, count) in enumerate(illegal):
            ch = os.path.join(tmp, "pr18-ver-bad-%d" % i)
            os.makedirs(ch)
            rc, out, err = call(ch, ["install", "codex"], "off")
            assert rc == 0, (rc, out, err)
            cfg = os.path.join(ch, "config.toml")
            sc = os.path.join(ch, ".wren-codex-state.json")
            st = json.load(open(sc, encoding="utf-8"))
            st["env_vars_version"] = ver
            open(sc, "w", encoding="utf-8").write(json.dumps(st))
            full = ["HERDR_SOCKET_PATH", "HERDR_BIN_PATH",
                    "HERDR_SESSION", "XDG_CONFIG_HOME"]
            names = full[:count]
            cur = open(cfg, encoding="utf-8").read()
            changed = re.sub(r'env_vars\s*=\s*\[[^\]]*\]',
                             "env_vars = " + json.dumps(names), cur, count=1)
            open(cfg, "w", encoding="utf-8").write(changed)
            rc, out, err = call(ch, ["uninstall", "codex"])
            assert rc == 0, (rc, out, err)
            after = open(cfg, encoding="utf-8").read() if os.path.exists(cfg) else ""
            assert _c11_env_val(after) == names if "env_vars" in after else False, \
                "PR18 illegal version %r deleted/changed env_vars: %r" % (ver, after)
            assert "command =" not in after and "tui_extensions_statusline" not in after, \
                "PR18 illegal version blocked other uninstall: %r" % after
        for i, ver in enumerate((1, 2)):
            ch = os.path.join(tmp, "pr18-ver-ok-%d" % i)
            os.makedirs(ch)
            rc, out, err = call(ch, ["install", "codex"], "off")
            assert rc == 0, (rc, out, err)
            cfg = os.path.join(ch, "config.toml")
            sc = os.path.join(ch, ".wren-codex-state.json")
            st = json.load(open(sc, encoding="utf-8"))
            st["env_vars_version"] = ver
            open(sc, "w", encoding="utf-8").write(json.dumps(st))
            names = ["HERDR_SOCKET_PATH", "HERDR_BIN_PATH"]
            if ver == 2:
                names += ["HERDR_SESSION", "XDG_CONFIG_HOME"]
            cur = open(cfg, encoding="utf-8").read()
            changed = re.sub(r'env_vars\s*=\s*\[[^\]]*\]',
                             "env_vars = " + json.dumps(names), cur, count=1)
            open(cfg, "w", encoding="utf-8").write(changed)
            rc, out, err = call(ch, ["uninstall", "codex"])
            assert rc == 0, (rc, out, err)
            after = open(cfg, encoding="utf-8").read() if os.path.exists(cfg) else ""
            assert "env_vars" not in after and "wren-statusline" not in after, \
                "PR18 valid version %r did not clean env_vars: %r" % (ver, after)

    def _pr18_version_reinstall_float():
        ch = os.path.join(tmp, "pr18-ver-reinstall")
        os.makedirs(ch)
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        cfg = os.path.join(ch, "config.toml")
        sc = os.path.join(ch, ".wren-codex-state.json")
        st = json.load(open(sc, encoding="utf-8"))
        st["env_vars_version"] = 2.0
        open(sc, "w", encoding="utf-8").write(json.dumps(st))
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        st2 = json.load(open(sc, encoding="utf-8"))
        assert type(st2.get("env_vars_version")) is int and \
            st2.get("env_vars_version") == 2, st2
        assert _c11_env_val(open(cfg, encoding="utf-8").read()) == [
            "HERDR_SOCKET_PATH", "HERDR_BIN_PATH", "HERDR_SESSION",
            "XDG_CONFIG_HOME"]
        cfg_b = open(cfg, "rb").read()
        sc_b = open(sc, "rb").read()
        rc, out, err = call(ch, ["install", "codex"], "off")
        assert rc == 0, (rc, out, err)
        assert open(cfg, "rb").read() == cfg_b and open(sc, "rb").read() == sc_b, \
            "PR18 version reinstall not byte-identical"

    _pr18_case("session", _pr18_session)
    _pr18_case("xdgempty", _pr18_xdg_empty)
    _pr18_case("positive", _pr18_positive)
    _pr18_case("xdgprio", _pr18_xdg_priority)
    _pr18_case("olduninst-empty", _pr18_old_uninstall_empty)
    _pr18_case("olduninst-orig", _pr18_old_uninstall_orig)
    _pr18_case("old-upgrade", _pr18_old_reinstall_upgrade)
    _pr18_case("new-user-removed", _pr18_new_user_removed)
    _pr18_case("orig-overlap", _pr18_orig_overlap)
    def _pr18_upgrade_user_edits():
        def raw(names):
            return ('env_vars = ' + json.dumps(names)
                    + ' # preserve this comment\n')

        def legacy_names(names):
            out = list(names)
            for n in ("HERDR_SOCKET_PATH", "HERDR_BIN_PATH"):
                if n not in out:
                    out.append(n)
            return out

        cases = [
            (["HERDR_SOCKET_PATH", "HERDR_BIN_PATH"], ["HERDR_SESSION"]),
            (["HERDR_SOCKET_PATH", "HERDR_BIN_PATH"], ["XDG_CONFIG_HOME"]),
            (["HERDR_SOCKET_PATH", "HERDR_BIN_PATH"],
             ["HERDR_SESSION", "XDG_CONFIG_HOME"]),
            (["HERDR_SOCKET_PATH", "HERDR_BIN_PATH"],
             ["XDG_CONFIG_HOME", "HERDR_SESSION"]),
            ([], ["HERDR_SESSION"]),
            ([], ["HERDR_SESSION", "XDG_CONFIG_HOME"]),
            (["HERDR_SOCKET_PATH", "HERDR_BIN_PATH"], []),
            (["USER_A"], []),
            (["USER_A"], ["USER_B"]),
            (["USER_A"], ["HERDR_SESSION", "XDG_CONFIG_HOME"]),
        ]
        for i, (initial, edits) in enumerate(cases):
            ch = os.path.join(tmp, "pr18-upg-%d" % i)
            os.makedirs(ch)
            cfg = os.path.join(ch, "config.toml")
            sc = os.path.join(ch, ".wren-codex-state.json")
            initial_text = ("[mcp_servers.wren-statusline]\n"
                            + (raw(initial) if initial else ""))
            open(cfg, "w", encoding="utf-8").write(initial_text)
            rc, out, err = call(ch, ["install", "codex"], "off")
            assert rc == 0, (rc, out, err)
            old_names = legacy_names(initial)
            cur = open(cfg, encoding="utf-8").read()
            legacy_cfg = re.sub(r'^env_vars[^\n]*$',
                                lambda _m: raw(old_names).rstrip("\n"),
                                cur, count=1, flags=re.M)
            assert legacy_cfg != cur, cur
            st = json.load(open(sc, encoding="utf-8"))
            st.pop("env_vars_version", None)
            open(sc, "w", encoding="utf-8").write(json.dumps(st))
            if edits:
                edited = re.sub(r'^env_vars[^\n]*$',
                                lambda _m: raw(old_names + edits).rstrip("\n"),
                                legacy_cfg, count=1, flags=re.M)
                assert edited != legacy_cfg, legacy_cfg
                open(cfg, "w", encoding="utf-8").write(edited)
            else:
                open(cfg, "w", encoding="utf-8").write(legacy_cfg)
            rc, out, err = call(ch, ["install", "codex"], "off")
            assert rc == 0, (rc, out, err)
            st2 = json.load(open(sc, encoding="utf-8"))
            assert type(st2.get("env_vars_version")) is int and \
                st2.get("env_vars_version") == 2, st2
            cfg_b = open(cfg, "rb").read()
            sc_b = open(sc, "rb").read()
            rc, out, err = call(ch, ["install", "codex"], "off")
            assert rc == 0, (rc, out, err)
            assert open(cfg, "rb").read() == cfg_b and \
                open(sc, "rb").read() == sc_b, \
                "PR18 upgrade reinstall not byte-identical %r %r" % (
                    initial, edits)
            rc, out, err = call(ch, ["uninstall", "codex"])
            assert rc == 0, (rc, out, err)
            result = open(cfg, encoding="utf-8").read() \
                if os.path.exists(cfg) else ""
            expected = (old_names + edits) if edits else initial
            got = _c11_env_val(result) if "env_vars" in result else []
            assert got == expected, \
                "PR18 upgrade %r + %r -> %r" % (initial, edits, got)
            if expected:
                assert raw(expected).strip() in result, \
                    "PR18 upgrade raw not restored %r + %r: %r" % (
                        initial, edits, result)

    _pr18_case("version-strict", _pr18_version_strict)
    _pr18_case("version-reinstall-float", _pr18_version_reinstall_float)
    _pr18_case("upgrade-user-edits", _pr18_upgrade_user_edits)
    assert not pr18_fail, "PR18 install failures: " + " | ".join(pr18_fail)

    ev_ok = ig.evidence()
    assert ev_ok, "installer left residual children or new zombies"


def _write_exec(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(path, 0o755)


def _log_lines(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return len([ln for ln in fh.read().splitlines() if ln.strip()])
    except OSError:
        return 0


def test_render(spawn, base_env, home, tmp, script):
    """C2 render/sanitize/git/resource checks."""
    c = spawn(base_env)
    rid = 1

    def read_state(cl, state, req_id, label="render"):
        params = {"uri": URI, "_meta": {STATE_META_KEY: state}}
        return tree_from_reply(cl.request(read_result(req_id, params)), label)

    # 1) control-character / bidi cleaning at the START of the field
    clean_cases = [
        ("\x1b Model", "Model"),                 # lone ESC
        ("\x1b[31mModel\x1b[0m", "Model"),       # CSI
        ("\x1b]0;title\x07Model", "Model"),      # OSC
        ("\nModel", "Model"),                    # newline
        ("\tModel", "Model"),                    # tab
        ("\x07Model", "Model"),                  # BEL
        ("\x7f\x80\x9fModel", "Model"),          # 0x7F..0x9F controls
        ("Mo\x85del", "Mo del"),                 # U+0085 flattened
        ("\u202eModel\u2066", "Model"),          # bidi controls
        ("\u200bModel", "Model"),                # zero-width space
        ("Mo\u2028del", "Mo del"),               # line separator flattened
    ]
    for evil, expected in clean_cases:
        _t, lines, _x = read_state(c, snapshot(home + "/ctl", evil), rid,
                                   "clean %r" % (evil,))
        rid += 1
        assert lines[1] == expected, \
            "clean %r -> %r (want %r)" % (evil, lines[1], expected)
        assert lines[0] == "~/ctl | codex", "line1=%r" % (lines[0],)
    _t, lines, _x = read_state(
        c, snapshot(home + "/\u202e/ctl", "Model"), rid, "cwd bidi")
    rid += 1
    assert lines[0] == "~//ctl | codex", "cwd bidi not stripped: %r" % (lines[0],)
    assert "\u202e" not in lines[0]
    _t, lines, _x = read_state(
        c, snapshot(home + "/ctl", "A‌B‍C"), rid, "zwnj/zwj")
    rid += 1
    assert lines[1] == "A‌B‍C", "ZWNJ/ZWJ lost: %r" % (lines[1],)

    # 2) codex never reads HERDR_*_ID env variables (herdr is queried instead)
    full_env = dict(base_env)
    full_env.update({"HERDR_WORKSPACE_ID": "wX", "HERDR_TAB_ID": "t:3",
                     "HERDR_PANE_ID": "p:7"})
    ch = spawn(full_env)
    _t, lines, _x = read_state(ch, snapshot(home + "/h", "Model"), 1, "herdr ids ignored")
    assert lines[0] == "~/h | codex", "HERDR_*_ID leaked: %r" % (lines[0],)
    _t, lines, _x = read_state(c, snapshot(home + "/h", "Model"), rid, "herdr none")
    rid += 1
    assert lines[0] == "~/h | codex", "herdr leaked when unset: %r" % (lines[0],)

    # 3) token accumulation: fallback gross-cached-write, other_input_tokens
    #    precedence, non-negative integer sanitize, hidden without usage
    tok_cases = [
        ({"total": {"total_input_tokens": 500, "output_tokens": 20,
                    "cache_read_input_tokens": 120,
                    "cache_write_input_tokens": 80}},
         "↑300 ↓20 | R120 | Model"),
        ({"total": {"total_input_tokens": 500, "output_tokens": 20,
                    "cache_read_input_tokens": 120,
                    "cache_write_input_tokens": 80,
                    "other_input_tokens": 40}},
         "↑40 ↓20 | R120 | Model"),
        ({"total": {"total_input_tokens": 100, "output_tokens": 5.9,
                    "cache_read_input_tokens": 30,
                    "cache_write_input_tokens": 10,
                    "other_input_tokens": -7}},
         "↑0 ↓5 | R30 | Model"),
        ({"total": {"total_input_tokens": 100, "output_tokens": 5.9,
                    "cache_read_input_tokens": 30,
                    "cache_write_input_tokens": 10,
                    "other_input_tokens": True}},
         "↑60 ↓5 | R30 | Model"),
        ({"total": {"total_input_tokens": 100, "output_tokens": 5.9,
                    "cache_read_input_tokens": 30,
                    "cache_write_input_tokens": 10,
                    "other_input_tokens": "bad"}},
         "↑60 ↓5 | R30 | Model"),
    ]
    for usage, expected in tok_cases:
        _t, lines, _x = read_state(
            c, snapshot(home + "/tok", "Model", usage=usage), rid, "tokens")
        rid += 1
        assert lines[1] == expected, "tokens %r -> %r (want %r)" % (
            usage, lines[1], expected)
    for usage in (None, {"total": "bad"}):
        st = snapshot(home + "/tok", "Model", usage=usage)
        if usage is None:
            st["thread"].pop("usage", None)
        _t, lines, _x = read_state(c, st, rid, "tokens hidden")
        rid += 1
        assert lines[1] == "Model", "usage missing not hidden: %r" % (lines[1],)

    # 4) ctx%: used/window, clamp, half-even, hidden without a positive window
    ctx_cases = [
        ({"used_tokens": 50000, "context_window_size": 200000},
         "25.00%/200K | Model"),
        ({"used_tokens": 500000, "context_window_size": 200000},
         "100.00%/200K | Model"),
        ({"used_tokens": -5, "context_window_size": 200000},
         "0.00%/200K | Model"),
        ({"used_tokens": 1000, "context_window_size": 800000},
         "0.12%/800K | Model"),
        ({"used_tokens": 3000, "context_window_size": 800000},
         "0.38%/800K | Model"),
    ]
    for context, expected in ctx_cases:
        _t, lines, _x = read_state(
            c, snapshot(home + "/ctx", "Model", usage={"context": context}),
            rid, "ctx")
        rid += 1
        assert lines[1] == expected, "ctx %r -> %r (want %r)" % (
            context, lines[1], expected)
    for context in ({"used_tokens": 100}, {"used_tokens": 100,
                                           "context_window_size": 0},
                    {"used_tokens": 100, "context_window_size": -1},
                    {"used_tokens": 100, "context_window_size": "200000"},
                    {"context_window_size": 200000}):
        _t, lines, _x = read_state(
            c, snapshot(home + "/ctx", "Model", usage={"context": context}),
            rid, "ctx hidden")
        rid += 1
        assert lines[1] == "Model", "ctx not hidden for %r: %r" % (
            context, lines[1])

    # 5) cost: shown when present, hidden when missing/invalid, never estimated
    _t, lines, _x = read_state(
        c, snapshot(home + "/cost", "Model",
                    usage={"cost": {"total_cost_usd": 1.84}}), rid, "cost")
    rid += 1
    assert lines[1] == "Model | $1.84", lines[1]
    for cost in (None, {"total_cost_usd": -1}, {"total_cost_usd": "x"}):
        usage = {} if cost is None else {"cost": cost}
        _t, lines, _x = read_state(
            c, snapshot(home + "/cost", "Model", usage=usage), rid, "cost hidden")
        rid += 1
        assert lines[1] == "Model", "cost not hidden: %r" % (lines[1],)

    # 6) full line2 order: tokens, R, ctx, model/reasoning, cost
    usage = {"total": {"total_input_tokens": 500, "output_tokens": 20,
                       "cache_read_input_tokens": 120,
                       "cache_write_input_tokens": 80},
             "context": {"used_tokens": 50000, "context_window_size": 200000},
             "cost": {"total_cost_usd": 1.84}}
    _t, lines, _x = read_state(
        c, snapshot(home + "/full", "Model", "high", usage=usage), rid, "order")
    rid += 1
    assert lines[1] == ("↑300 ↓20 | R120 | 25.00%/200K | "
                        "Model · high | $1.84"), lines[1]
    assert lines[0] == "~/full | codex", lines[0]

    # 7) oversized fields are truncated to LINE_MAX_CELLS, still two lines
    huge_cwd = os.path.join(home, "\x1b[31m" + "A" * 70000 + "\nsecond")
    _t, lines, _x = read_state(
        c, snapshot(huge_cwd, "M" * 70000, "\t" + "R" * 70000), rid, "huge")
    rid += 1
    assert lines[0].startswith("~/") and "codex" in lines[0]
    assert "A" * 5000 not in lines[0] and "M" * 5000 not in lines[1]
    assert dwidth(lines[0]) <= LINE_MAX_CELLS
    assert dwidth(lines[1]) <= LINE_MAX_CELLS
    cjk_cwd = os.path.join(home, "目录" * 8000)
    _t, lines, _x = read_state(
        c, snapshot(cjk_cwd, "模型" * 8000, "思考" * 8000),
        rid, "huge cjk")
    rid += 1
    assert "模型" in lines[1]
    assert dwidth(lines[0]) <= LINE_MAX_CELLS and dwidth(lines[1]) <= LINE_MAX_CELLS

    # 8) git: 7s per-cwd TTL, parse, sanitized branch
    fakebin = os.path.join(tmp, "fakebin")
    os.makedirs(fakebin)
    git_log = os.path.join(tmp, "git.log")
    open(git_log, "w").close()
    _write_exec(os.path.join(fakebin, "git"),
                "#!/bin/sh\n"
                "printf 'x\\n' >> \"$FAKE_GIT_LOG\"\n"
                "printf '# branch.head main\\n# branch.ab +1 -2\\n"
                "? new.txt\\n"
                "1 .D N... 100644 100644 100644 a a del.txt\\n"
                "1 .M N... 100644 100644 100644 a a mod.txt\\n'\n")
    genv = dict(base_env)
    genv["PATH"] = fakebin + os.pathsep + base_env.get("PATH", "")
    genv["FAKE_GIT_LOG"] = git_log
    cg = spawn(genv)
    gdir = os.path.join(tmp, "gitrepo")
    os.makedirs(gdir)
    stg = snapshot(gdir, "Model", thread_id="tg")
    lines = ["", ""]
    for attempt in range(10):
        _t, lines, _x = tree_from_reply(cg.request(read_result(
            600 + attempt, {"uri": URI, "_meta": {STATE_META_KEY: stg}})),
            "git ttl warmup")
        if "main ↑1↓2 +1 ~1 ✱1" in lines[0]:
            break
    else:
        raise AssertionError("git segment never appeared during warmup: %r "
                             "(spawns=%d)" % (lines[0], _log_lines(git_log)))
    assert "gitrepo" in lines[0] and lines[0].index("gitrepo") < lines[0].index("main") \
        and lines[0].endswith(" | codex"), lines[0]
    warm_spawns = _log_lines(git_log)
    assert warm_spawns >= 1, "fake git never started during warmup"
    for i in range(3):
        _t, lines, _x = tree_from_reply(cg.request(read_result(
            620 + i, {"uri": URI, "_meta": {STATE_META_KEY: stg}})),
            "git ttl")
        assert "main ↑1↓2 +1 ~1 ✱1" in lines[0], \
            "%r (git spawns=%d)" % (lines[0], _log_lines(git_log))
    spawned = _log_lines(git_log)
    assert spawned == warm_spawns, \
        "git spawned %d extra times within 7s TTL (warm=%d)" % (
            spawned - warm_spawns, warm_spawns)

    fakebin2 = os.path.join(tmp, "fakebin2")
    os.makedirs(fakebin2)
    log2 = os.path.join(tmp, "git2.log")
    open(log2, "w").close()
    _write_exec(os.path.join(fakebin2, "git"),
                "#!" + sys.executable + "\n"
                "import os, sys\n"
                "open(os.environ['FAKE_GIT_LOG'], 'a').write('x\\n')\n"
                "sys.stdout.buffer.write(b'# branch.head ma\\x1b[31min"
                "\\xe2\\x80\\xae\\n')\n")
    genv2 = dict(base_env)
    genv2["PATH"] = fakebin2 + os.pathsep + base_env.get("PATH", "")
    genv2["FAKE_GIT_LOG"] = log2
    cg2 = spawn(genv2)
    lines = ["", ""]
    for attempt in range(3):
        _t, lines, _x = tree_from_reply(cg2.request(read_result(
            650 + attempt, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                gdir, "Model")}})), "git branch clean")
        if "main" in lines[0]:
            break
    assert "main" in lines[0], "branch not cleaned: %r" % (lines[0],)
    assert "\x1b" not in lines[0] and "\u202e" not in lines[0]

    # 9) hung git: ~0.8s timeout hides git, no orphan grandchild
    hangbin = os.path.join(tmp, "hangbin")
    os.makedirs(hangbin)
    hang_log = os.path.join(tmp, "hang.log")
    open(hang_log, "w").close()
    _write_exec(os.path.join(hangbin, "git"),
                "#!/bin/sh\n"
                "printf 'x\\n' >> \"$FAKE_GIT_LOG\"\n"
                + shlex.quote(sys.executable)
                + " -c 'import time; time.sleep(60)' \"$FAKE_GIT_TAG\" &\n"
                "sleep 60\n")
    tag = "codexhang-%d-timeout" % os.getpid()
    henv = dict(base_env)
    henv["PATH"] = hangbin + os.pathsep + base_env.get("PATH", "")
    henv["FAKE_GIT_LOG"] = hang_log
    henv["FAKE_GIT_TAG"] = tag
    chg = spawn(henv)
    t0 = time.monotonic()
    _t, lines, _x = tree_from_reply(chg.request(read_result(
        700, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(gdir, "Model")}}),
        timeout=5.0), "hung git")
    elapsed = time.monotonic() - t0
    assert 0.5 <= elapsed <= 1.5, \
        "hung git read took %.2fs (expect ~0.8s timeout)" % elapsed
    assert "main" not in lines[0] and lines[0].endswith(" | codex"), lines[0]
    assert _log_lines(hang_log) >= 1, "fake git never started"
    assert_tag_gone(tag, 1.5, "git timeout")

    # 9b) a transient timeout must not be cached: first git hangs 2s, later
    #     runs recover; the next 1s reads must show git and spawn it again
    recbin = os.path.join(tmp, "recbin")
    os.makedirs(recbin)
    rec_log = os.path.join(tmp, "rec.log")
    open(rec_log, "w").close()
    _write_exec(os.path.join(recbin, "git"),
                "#!/bin/sh\n"
                "printf 'x\\n' >> \"$FAKE_GIT_LOG\"\n"
                "n=$(wc -l < \"$FAKE_GIT_LOG\" | tr -d ' ')\n"
                "if [ \"$n\" -eq 1 ]; then sleep 2; exit 0; fi\n"
                "printf '# branch.head main\\n# branch.ab +1 -2\\n'\n")
    renv = dict(base_env)
    renv["PATH"] = recbin + os.pathsep + base_env.get("PATH", "")
    renv["FAKE_GIT_LOG"] = rec_log
    crec = spawn(renv)
    first_spawns = 0
    for attempt in range(5):
        t0 = time.monotonic()
        _t, lines, _x = tree_from_reply(crec.request(read_result(
            750 + attempt, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                gdir, "Model")}}), timeout=5.0), "transient timeout")
        elapsed = time.monotonic() - t0
        assert 0.5 <= elapsed <= 1.6, \
            "transient timeout read took %.2fs (expect ~0.8s timeout)" % elapsed
        assert "main" not in lines[0] and lines[0].endswith(" | codex"), lines[0]
        first_spawns = _log_lines(rec_log)
        if first_spawns >= 1:
            break
    assert first_spawns >= 1, \
        "fake git never started for transient timeout (spawns=%d)" % first_spawns
    for i in range(3):
        time.sleep(1.0)
        _t, lines, _x = tree_from_reply(crec.request(read_result(
            760 + i, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                gdir, "Model")}}), timeout=5.0), "recover")
        if i == 0:
            assert "main" in lines[0], \
                "git did not recover after transient timeout: %r (spawns=%d)" \
                % (lines[0], _log_lines(rec_log))
            assert _log_lines(rec_log) > first_spawns, \
                "git spawn count did not increase after timeout: %d" \
                % _log_lines(rec_log)
        else:
            assert "main" in lines[0], \
                "git segment lost after recovery: %r" % (lines[0],)

    # 10) SIGTERM/SIGHUP/SIGINT while git is hung: rc 0, no orphan, no traceback
    for sig_name in ("SIGTERM", "SIGHUP", "SIGINT"):
        sig = getattr(signal, sig_name)
        st = "codexhang-%d-%s" % (os.getpid(), sig_name)
        senv = dict(henv)
        senv["FAKE_GIT_TAG"] = st
        cs = spawn(senv)
        cs.send_obj(read_result(800, {"uri": URI,
                                      "_meta": {STATE_META_KEY: snapshot(
                                          gdir, "Model")}}))
        deadline = time.time() + 3.0
        while time.time() < deadline and not tag_rows(st):
            time.sleep(0.02)
        assert tag_rows(st), "hung git did not start for %s" % sig_name
        os.kill(cs.p.pid, sig)
        fin = cs.finish(timeout=5.0)
        assert not fin["timed_out"], "%s: server did not exit" % sig_name
        assert fin["rc"] == 0, "%s: rc=%r (want 0)" % (sig_name, fin["rc"])
        assert fin["stderr"] == b"", "%s: stderr=%r" % (sig_name, fin["stderr"])
        assert_tag_gone(st, 1.5, sig_name)

    # 11) LRU: 70 threads/cwds evict oldest, cached tail stays; RSS bounded
    spec = importlib.util.spec_from_file_location("wren_codex_under_test", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    lru = mod._LRU(64)
    for i in range(70):
        lru.put("k%d" % i, i)
    assert len(lru) == 64 and lru.get("k0") is None and lru.get("k69") == 69, \
        "module LRU is not bounded at 64"

    lru_log = os.path.join(tmp, "lru.log")
    open(lru_log, "w").close()
    lru_env = dict(genv)
    lru_env["FAKE_GIT_LOG"] = lru_log
    cl = spawn(lru_env)
    dirs1 = [os.path.join(tmp, "lru1", "d%d" % i) for i in range(70)]
    dirs2 = [os.path.join(tmp, "lru2", "d%d" % i) for i in range(70)]
    for d in dirs1 + dirs2:
        os.makedirs(d)
    for i, d in enumerate(dirs1):
        _t, lines, _x = tree_from_reply(cl.request(read_result(
            1000 + i, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                d, "Model", thread_id="t%d" % i)}})), "lru")
        assert "main" in lines[0]
    assert _log_lines(lru_log) == 70, "70 unique cwds spawned %d gits" \
        % _log_lines(lru_log)
    tree_from_reply(cl.request(read_result(
        1200, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
            dirs1[0], "Model", thread_id="t0")}})), "lru evict")
    n2 = _log_lines(lru_log)
    assert n2 == 71, "evicted cwd #0 reused cache (spawns=%d)" % n2
    tree_from_reply(cl.request(read_result(
        1201, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
            dirs1[-1], "Model", thread_id="t69")}})), "lru hit")
    n3 = _log_lines(lru_log)
    assert n3 == 71, "cached cwd #69 respawned git (spawns=%d)" % n3
    rss1 = rss_kb(cl.p.pid)
    for i, d in enumerate(dirs2):
        tree_from_reply(cl.request(read_result(
            1300 + i, {"uri": URI, "_meta": {STATE_META_KEY: snapshot(
                d, "Model", thread_id="u%d" % i)}})), "lru2")
    rss2 = rss_kb(cl.p.pid)
    assert rss1 > 0 and rss2 > 0, "could not read server RSS"
    assert rss2 - rss1 <= 4096, \
        "RSS grew %d KiB over 70 more LRU reads" % (rss2 - rss1)
    print("RSS LRU evidence: %d KiB -> %d KiB after 70 more threads/cwds"
          % (rss1, rss2))

    # 12) stdin line > 8 MiB: -32600, line discarded, server keeps serving
    co = spawn(base_env)
    pad = b"x" * (8 * 1024 * 1024 + 1024)
    co.send_raw(b'{"jsonrpc":"2.0","id":1,"method":"ping","pad":"'
                + pad + b'"}\n')
    r = co.read_line(timeout=10.0)
    assert r.get("error", {}).get("code") == -32600 and r.get("id") is None, \
        "overlong stdin line reply %r" % (r,)
    r2 = co.request({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert r2.get("id") == 2 and r2.get("result") == {} and "error" not in r2, \
        "server did not keep serving after overlong line: %r" % (r2,)


    # ---- C11: herdr pane lookup, narrow tier and width clipping ----
    c11_fail = []
    wren_cwd = os.path.realpath(os.getcwd())

    def _c11_mk(cwd, tid=None, name=None, model="Model", reasoning=None,
                usage=None):
        m = {"display_name": model}
        if reasoning is not None:
            m["reasoning_level"] = reasoning
        th = {"workspace": {"cwd": cwd}, "model": m}
        if tid is not None:
            th["id"] = tid
        if name is not None:
            th["name"] = name
        if usage is not None:
            th["usage"] = usage
        return {"thread": th}

    def _c11_ent(ws, tab, pane, title=None, cwd=None, agent="codex",
                 session=None):
        d = {"agent": agent, "cwd": cwd or wren_cwd,
             "foreground_cwd": cwd or wren_cwd,
             "workspace_id": ws, "tab_id": tab, "pane_id": pane}
        if title is not None:
            d["terminal_title_stripped"] = title
        if session is not None:
            d["agent_session"] = session
        return d

    def _c11_list(entries):
        return {"id": "cli:agent:list",
                "result": {"type": "agent_list", "agents": entries}}

    def _c11_layout(pane, width):
        panes = []
        if width is not None:
            panes = [{"pane_id": pane, "focused": True,
                      "rect": {"x": 0, "y": 0, "width": width, "height": 20}}]
        return {"id": "cli:pane:layout",
                "result": {"type": "pane_layout", "layout": {"panes": panes}}}

    def _c11_herdr(name, cfg, sock_rel=None):
        base = os.path.join(tmp, "c11-" + name)
        bindir = os.path.join(base, "bin")
        os.makedirs(bindir, exist_ok=True)
        counter = os.path.join(bindir, "calls.log")
        open(counter, "w").close()
        fake = os.path.join(bindir, "herdr")
        body = ("#!" + sys.executable + "\n"
                "import json, os, sys, time\n"
                "try:\n"
                "    open(%r, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                "except Exception:\n"
                "    pass\n"
                "sock = os.environ.get('HERDR_SOCKET_PATH', '')\n"
                "try:\n"
                "    cfg = json.load(open(sock + '.json'))\n"
                "except Exception:\n"
                "    sys.exit(2)\n"
                "a = sys.argv[1:]\n"
                "if a[:2] == ['agent', 'list']:\n"
                "    time.sleep(float(cfg.get('sleep_agent', 0)))\n"
                "    if cfg.get('rc_agent'):\n"
                "        sys.exit(int(cfg['rc_agent']))\n"
                "    sys.stdout.write(json.dumps(cfg.get('agent_list', {})))\n"
                "elif a[:2] == ['pane', 'layout']:\n"
                "    time.sleep(float(cfg.get('sleep_layout', 0)))\n"
                "    if cfg.get('rc_layout'):\n"
                "        sys.exit(int(cfg['rc_layout']))\n"
                "    sys.stdout.write(json.dumps(cfg.get('pane_layout', {})))\n"
                "else:\n"
                "    sys.exit(2)\n") % counter
        with open(fake, "w") as fh:
            fh.write(body)
        os.chmod(fake, 0o755)
        sock = (os.path.join(base, sock_rel) if sock_rel
                else os.path.join(base, "sock"))
        sock_dir = os.path.dirname(sock)
        if sock_dir and not os.path.isdir(sock_dir):
            os.makedirs(sock_dir, exist_ok=True)
        with open(sock + ".json", "w") as fh:
            json.dump(cfg, fh)
        if cfg.get("socket_exists", True):
            open(sock, "w").close()
        # Warm the freshly written executable once (macOS first-exec scan adds
        # ~0.4s on a new script file), then reset the call counter.
        try:
            subprocess.run([fake, "warmup"],
                           env={"HERDR_SOCKET_PATH": sock,
                                "PATH": os.environ.get("PATH", ""),
                                "HOME": os.environ.get("HOME", "")},
                           stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=5)
        except Exception:
            pass
        open(counter, "w").close()
        return fake, sock, counter, bindir

    def _c11_env(bindir, sock, binpath=None, with_sock=True, xdg=None,
                 home=None, session=None):
        env = dict(base_env)
        env.pop("HERDR_SOCKET_PATH", None)
        env.pop("HERDR_BIN_PATH", None)
        env.pop("HERDR_SESSION", None)
        env.pop("XDG_CONFIG_HOME", None)
        if xdg is not None:
            env["XDG_CONFIG_HOME"] = xdg
        if home is not None:
            env["HOME"] = home
        if session is not None:
            env["HERDR_SESSION"] = session
        env["PATH"] = bindir + os.pathsep + base_env.get("PATH", "")
        if with_sock:
            env["HERDR_SOCKET_PATH"] = sock
        if binpath is not None:
            env["HERDR_BIN_PATH"] = binpath
        return env

    def _c11_calls(counter):
        with open(counter) as fh:
            return len([x for x in fh.read().splitlines() if x.strip()])

    def _c11_read(cl, snap, reqid):
        reply = cl.request(read_result(reqid, {"uri": URI,
                                               "_meta": {STATE_META_KEY: snap}}))
        return tree_from_reply(reply, "c11")

    def _c11_case(name, fn):
        try:
            fn()
            print("C11 herdr %s: PASS" % name)
        except Exception as exc:
            c11_fail.append("%s: %s" % (name, exc))

    def _c11_s_unique():
        fake, sock, counter, bindir = _c11_herdr(
            "unique", {"agent_list": _c11_list([_c11_ent("wX", "t1", "p5")]),
                       "pane_layout": _c11_layout("p5", 140)})
        cl = spawn(_c11_env(bindir, sock, fake))
        t0 = time.time()
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-unique"), 1)
        dt = time.time() - t0
        assert "wX:t1:p5" in lines[0], lines[0]
        assert _c11_calls(counter) == 2, _c11_calls(counter)
        print("C11 unique read %.3fs calls=%d" % (dt, _c11_calls(counter)))

    def _c11_s_realids():
        fake, sock, counter, bindir = _c11_herdr(
            "realids", {"agent_list": _c11_list([
                _c11_ent("wC", "wC:t1", "wC:p1M")]),
                "pane_layout": _c11_layout("wC:p1M", 140)})
        cl = spawn(_c11_env(bindir, sock, fake))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-realids"), 1)
        assert "wC:t1:p1M" in lines[0], lines[0]
        assert "wC:wC" not in lines[0], lines[0]
        assert _c11_calls(counter) == 2, _c11_calls(counter)
        with open(counter) as fh:
            calls = fh.read()
        assert "--pane wC:p1M" in calls, calls

    def _c11_s_multi():
        fake, sock, counter, bindir = _c11_herdr(
            "multi", {"agent_list": _c11_list([
                _c11_ent("w1", "t1", "p1", title="Alpha | Proj"),
                _c11_ent("w2", "t2", "p2", title="Beta | Proj")]),
                "pane_layout": _c11_layout("p1", 140)})
        cl = spawn(_c11_env(bindir, sock, fake))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-multi1",
                                              name="Alpha"), 1)
        assert "w1:t1:p1" in lines[0], lines[0]
        assert "w2:t2:p2" not in lines[0], lines[0]
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-multi2",
                                              name="Alph"), 2)
        assert "w1:t1:p1" not in lines[0] and "w2:t2:p2" not in lines[0], lines[0]

    def _c11_s_unnamed():
        fake, sock, counter, bindir = _c11_herdr(
            "unnamed", {"agent_list": _c11_list([
                _c11_ent("w1", "t1", "p1", title="Alpha | Proj"),
                _c11_ent("w2", "t2", "p2", title="codex")]),
                "pane_layout": _c11_layout("p1", 140)})
        cl = spawn(_c11_env(bindir, sock, fake))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-unnamed",
                                              name="Alpha"), 1)
        assert "w1:t1:p1" not in lines[0] and "w2:t2:p2" not in lines[0], lines[0]
        assert _c11_calls(counter) == 1, _c11_calls(counter)

    def _c11_s_zero():
        fake, sock, counter, bindir = _c11_herdr(
            "zero", {"agent_list": _c11_list([
                _c11_ent("w1", "t1", "p1", agent="claude")]),
                "pane_layout": _c11_layout("p1", 140)})
        cl = spawn(_c11_env(bindir, sock, fake))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-zero"), 1)
        assert "w1:t1:p1" not in lines[0], lines[0]
        assert _c11_calls(counter) == 1, _c11_calls(counter)

    def _c11_s_snapcwd():
        fake, sock, counter, bindir = _c11_herdr(
            "snapcwd", {"agent_list": _c11_list([_c11_ent("w1", "t1", "p1")]),
                        "pane_layout": _c11_layout("p1", 140)})
        other = os.path.join(tmp, "c11-other")
        os.makedirs(other, exist_ok=True)
        cl = spawn(_c11_env(bindir, sock, fake))
        _t, lines, _x = _c11_read(cl, _c11_mk(other, tid="c11-snapcwd"), 1)
        assert "w1:t1:p1" not in lines[0], lines[0]
        assert _c11_calls(counter) == 0, _c11_calls(counter)

    def _c11_s_timeout():
        fake, sock, counter, bindir = _c11_herdr(
            "timeout", {"agent_list": _c11_list([_c11_ent("w1", "t1", "p1")]),
                        "pane_layout": _c11_layout("p1", 140),
                        "sleep_agent": 2.0})
        cl = spawn(_c11_env(bindir, sock, fake))
        snap = _c11_mk(wren_cwd, tid="c11-timeout")
        t0 = time.time()
        _t, lines, _x = _c11_read(cl, snap, 1)
        dt = time.time() - t0
        assert "w1:t1:p1" not in lines[0], lines[0]
        assert dt <= 1.5, "timeout read took %.3fs" % dt
        assert _c11_calls(counter) == 1, _c11_calls(counter)
        assert_tag_gone(fake, 1.0, "c11 herdr timeout")
        t1 = time.time()
        _t, lines2, _x = _c11_read(cl, snap, 2)
        dt2 = time.time() - t1
        assert "w1:t1:p1" not in lines2[0], lines2[0]
        assert _c11_calls(counter) == 1, \
            "negative cache respawned: %d" % _c11_calls(counter)
        print("C11 timeout read %.3fs; negative-cache read %.3fs calls=%d"
              % (dt, dt2, _c11_calls(counter)))

    def _c11_width_scenario(name, tid, width, model="m[1m]", reasoning="high"):
        codex_home = base_env["CODEX_HOME"]
        p = rollout_file(codex_home, tid)
        write_ev(p, [
            ev_tc(U(20000, 13884, 0, 3000), U(20000, 13884, 0, 3000),
                  window=1000000, ordinal=1),
            ev_task_complete(7000, ordinal=2)])
        fake, sock, counter, bindir = _c11_herdr(
            name, {"agent_list": _c11_list([_c11_ent("wX", "t1", "p5")]),
                   "pane_layout": _c11_layout("p5", width)})
        cl = spawn(_c11_env(bindir, sock, fake))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid=tid, model=model,
                                              reasoning=reasoning), 1)
        return lines

    def _c11_s_width65():
        lines = _c11_width_scenario("w65", "c11-w65", 65)
        assert lines[1] == "6K/3K|◈69.42%|▂2% ⏱7.0s|m · hi", repr(lines[1])
        assert dwidth(lines[0]) <= 63 and dwidth(lines[1]) <= 63, \
            (dwidth(lines[0]), dwidth(lines[1]))
        print("C11 width65 lines: %r / %r" % (lines[0], lines[1]))

    def _c11_s_width66():
        lines = _c11_width_scenario("w66", "c11-w66", 66)
        assert "↑6K ↓3K" in lines[1] and "CH69.42%" in lines[1], lines[1]
        assert "TTFT 7.0s" in lines[1] and "m[1m] · high" in lines[1], lines[1]
        assert "◈" not in lines[1], lines[1]
        assert dwidth(lines[0]) <= 64 and dwidth(lines[1]) <= 64, \
            (dwidth(lines[0]), dwidth(lines[1]))
        print("C11 width66 lines: %r / %r" % (lines[0], lines[1]))

    def _c11_s_clip():
        lines = _c11_width_scenario("clip", "c11-clip", 65,
                                    model="M" * 100, reasoning=None)
        assert dwidth(lines[0]) <= 63 and dwidth(lines[1]) <= 63, \
            (dwidth(lines[0]), dwidth(lines[1]))
        assert "M" * 10 in lines[1], lines[1]

    def _c11_s_layoutfail():
        fake, sock, counter, bindir = _c11_herdr(
            "layoutfail", {"agent_list": _c11_list([_c11_ent("wX", "t1", "p5")]),
                           "pane_layout": _c11_layout("p5", 65),
                           "rc_layout": 1})
        cl = spawn(_c11_env(bindir, sock, fake))
        snap = _c11_mk(wren_cwd, tid="c11-layoutfail", usage={
            "total": {"total_input_tokens": 1000, "output_tokens": 10,
                      "cache_read_input_tokens": 900}})
        _t, lines, _x = _c11_read(cl, snap, 1)
        assert "wX:t1:p5" in lines[0], lines[0]
        assert "↑100 ↓10" in lines[1] and "◈" not in lines[1], lines[1]
        assert _c11_calls(counter) == 2, _c11_calls(counter)

    def _c11_s_nosocket():
        fake, sock, counter, bindir = _c11_herdr(
            "nosock", {"agent_list": _c11_list([_c11_ent("wX", "t1", "p5")]),
                       "pane_layout": _c11_layout("p5", 140)})
        cl = spawn(_c11_env(bindir, sock, fake, with_sock=False))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-nosock"), 1)
        assert "wX:t1:p5" not in lines[0], lines[0]
        assert _c11_calls(counter) == 0, _c11_calls(counter)
        env = _c11_env(bindir, sock, fake, with_sock=False)
        env["HERDR_SOCKET_PATH"] = os.path.join(tmp, "c11-missing-sock")
        cl2 = spawn(env)
        _t, lines, _x = _c11_read(cl2, _c11_mk(wren_cwd, tid="c11-missing"), 1)
        assert "wX:t1:p5" not in lines[0], lines[0]
        assert _c11_calls(counter) == 0, _c11_calls(counter)

    def _c11_s_binfallback():
        fake, sock, counter, bindir = _c11_herdr(
            "binfb", {"agent_list": _c11_list([_c11_ent("wX", "t1", "p5")]),
                      "pane_layout": _c11_layout("p5", 140)})
        cl = spawn(_c11_env(bindir, sock, "relative/herdr"))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-binfb"), 1)
        assert "wX:t1:p5" in lines[0], lines[0]
        assert _c11_calls(counter) == 2, _c11_calls(counter)

    def _c11_s_exact():
        fake, sock, counter, bindir = _c11_herdr(
            "exact", {
                "agent_list": _c11_list([
                    _c11_ent("w1", "t1", "p1", title="Alpha | Proj",
                             session={"value": "other-thread"}),
                    _c11_ent("w2", "w2:t2", "w2:p2", title="Beta | Proj",
                             session={"value": "tid-exact"}),
                ]),
                "pane_layout": _c11_layout("w2:p2", 140)})
        cl = spawn(_c11_env(bindir, sock, fake))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="tid-exact",
                                              name="Alpha"), 1)
        assert "w2:t2:p2" in lines[0] and "w1:t1:p1" not in lines[0], lines[0]
        assert _c11_calls(counter) == 2, _c11_calls(counter)
        with open(counter) as fh:
            calls = fh.read()
        assert "agent list" in calls and "pane layout --pane w2:p2" in calls, \
            calls

    def _c11_s_stale():
        fake, sock, counter, bindir = _c11_herdr(
            "stale", {
                "agent_list": _c11_list([
                    _c11_ent("w1", "t1", "p1", title="Alpha | Proj",
                             session={"value": "stale-other"}),
                ]),
                "pane_layout": _c11_layout("p1", 140)})
        cl = spawn(_c11_env(bindir, sock, fake))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="tid-current",
                                              name="Alpha"), 1)
        assert "w1:t1:p1" not in lines[0], lines[0]
        assert _c11_calls(counter) == 1, _c11_calls(counter)

    def _c11_s_null_session():
        fake, sock, counter, bindir = _c11_herdr(
            "nullsess", {
                "agent_list": _c11_list([
                    _c11_ent("w1", "t1", "p1", title="Alpha | Proj",
                             session=None),
                ]),
                "pane_layout": _c11_layout("p1", 140)})
        ent = _c11_list([_c11_ent("w1", "t1", "p1")])["result"]["agents"][0]
        ent["agent_session"] = None
        cfg = os.path.join(tmp, "c11-nullsess", "sock.json")
        data = json.load(open(cfg, encoding="utf-8"))
        data["agent_list"] = {"id": "cli:agent:list", "result": {
            "type": "agent_list", "agents": [ent]}}
        json.dump(data, open(cfg, "w", encoding="utf-8"))
        cl = spawn(_c11_env(bindir, sock, fake))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="tid-null"), 1)
        assert "w1:t1:p1" in lines[0], lines[0]
        assert _c11_calls(counter) == 2, _c11_calls(counter)

    def _c11_s_dupe_session():
        fake, sock, counter, bindir = _c11_herdr(
            "dupesess", {
                "agent_list": _c11_list([
                    _c11_ent("w1", "t1", "p1", title="Alpha | Proj",
                             session={"value": "tid-dup"}),
                    _c11_ent("w2", "t2", "p2", title="Beta | Proj",
                             session={"value": "tid-dup"}),
                ]),
                "pane_layout": _c11_layout("p1", 140)})
        cl = spawn(_c11_env(bindir, sock, fake))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="tid-dup",
                                              name="Alpha"), 1)
        assert "w1:t1:p1" not in lines[0] and "w2:t2:p2" not in lines[0], \
            lines[0]
        assert _c11_calls(counter) == 1, _c11_calls(counter)

    _c11_case("exact", _c11_s_exact)
    _c11_case("stale", _c11_s_stale)
    _c11_case("nullsess", _c11_s_null_session)
    _c11_case("dupesess", _c11_s_dupe_session)
    def _c11_s_defaultxdg():
        fake, sock, counter, bindir = _c11_herdr(
            "defaultxdg",
            {"agent_list": _c11_list([
                _c11_ent("wX", "t1", "p5",
                         session={"value": "c11-defaultxdg"})]),
             "pane_layout": _c11_layout("p5", 140)},
            sock_rel="xdg/herdr/herdr.sock")
        xdg = os.path.join(tmp, "c11-defaultxdg", "xdg")
        cl = spawn(_c11_env(bindir, "", binpath=fake, with_sock=False,
                            xdg=xdg))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-defaultxdg"), 1)
        assert "wX:t1:p5" in lines[0], lines[0]
        assert _c11_calls(counter) == 2, _c11_calls(counter)

    def _c11_s_defaulthome():
        fake, sock, counter, bindir = _c11_herdr(
            "defaulthome",
            {"agent_list": _c11_list([
                _c11_ent("wX", "t1", "p5",
                         session={"value": "c11-defaulthome"})]),
             "pane_layout": _c11_layout("p5", 140)},
            sock_rel=".config/herdr/herdr.sock")
        base = os.path.join(tmp, "c11-defaulthome")
        cl = spawn(_c11_env(bindir, "", binpath=fake, with_sock=False,
                            xdg=None, home=base))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-defaulthome"), 1)
        assert "wX:t1:p5" in lines[0], lines[0]
        assert _c11_calls(counter) == 2, _c11_calls(counter)

    def _c11_s_staleenv():
        fake, sock, counter, bindir = _c11_herdr(
            "staleenv",
            {"agent_list": _c11_list([_c11_ent("wX", "t1", "p5")]),
             "pane_layout": _c11_layout("p5", 140)},
            sock_rel="xdg/herdr/herdr.sock")
        xdg = os.path.join(tmp, "c11-staleenv", "xdg")
        stale = os.path.join(tmp, "c11-staleenv", "missing.sock")
        cl = spawn(_c11_env(bindir, stale, binpath=fake, with_sock=True,
                            xdg=xdg))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-stale"), 1)
        assert "wX:t1:p5" not in lines[0], lines[0]
        assert _c11_calls(counter) == 0, _c11_calls(counter)

    def _c11_s_sessionnoprobe():
        fake, sock, counter, bindir = _c11_herdr(
            "sessionnoprobe",
            {"agent_list": _c11_list([_c11_ent("wX", "t1", "p5")]),
             "pane_layout": _c11_layout("p5", 140)},
            sock_rel="xdg/herdr/herdr.sock")
        xdg = os.path.join(tmp, "c11-sessionnoprobe", "xdg")
        cl = spawn(_c11_env(bindir, "", binpath=fake, with_sock=False,
                            xdg=xdg, session="foo"))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-sessionnp"), 1)
        assert "wX:t1:p5" not in lines[0], lines[0]
        assert _c11_calls(counter) == 0, _c11_calls(counter)

    def _c11_s_xdgprecedence():
        fake, sock, counter, bindir = _c11_herdr(
            "xdgprecedence",
            {"agent_list": _c11_list([_c11_ent("wX", "t1", "p5")]),
             "pane_layout": _c11_layout("p5", 140)},
            sock_rel=".config/herdr/herdr.sock")
        base = os.path.join(tmp, "c11-xdgprecedence")
        xdg = os.path.join(base, "xdg-empty")
        os.makedirs(xdg, exist_ok=True)
        cl = spawn(_c11_env(bindir, "", binpath=fake, with_sock=False,
                            xdg=xdg, home=base))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-xdgprec"), 1)
        assert "wX:t1:p5" not in lines[0], lines[0]
        assert _c11_calls(counter) == 0, _c11_calls(counter)

    def _c11_s_defaulttitle():
        fake, sock, counter, bindir = _c11_herdr(
            "defaulttitle",
            {"agent_list": _c11_list([
                _c11_ent("wX", "t1", "p5", title="Alpha | Proj")]),
             "pane_layout": _c11_layout("p5", 140)},
            sock_rel="xdg/herdr/herdr.sock")
        xdg = os.path.join(tmp, "c11-defaulttitle", "xdg")
        cl = spawn(_c11_env(bindir, "", binpath=fake, with_sock=False,
                            xdg=xdg))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-dtitle",
                                              name="Alpha"), 1)
        assert "wX:t1:p5" in lines[0], lines[0]
        assert _c11_calls(counter) == 2, _c11_calls(counter)

    def _c11_s_defaulttitleconflict():
        fake, sock, counter, bindir = _c11_herdr(
            "defaulttitleconflict",
            {"agent_list": _c11_list([
                _c11_ent("wX", "t1", "p5", title="Beta | Proj")]),
             "pane_layout": _c11_layout("p5", 140)},
            sock_rel="xdg/herdr/herdr.sock")
        xdg = os.path.join(tmp, "c11-defaulttitleconflict", "xdg")
        cl = spawn(_c11_env(bindir, "", binpath=fake, with_sock=False,
                            xdg=xdg))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-dtconf",
                                              name="Alpha"), 1)
        assert "wX:t1:p5" not in lines[0], lines[0]
        assert _c11_calls(counter) == 1, _c11_calls(counter)

    def _c11_s_defaulttitleunnamed():
        fake, sock, counter, bindir = _c11_herdr(
            "defaulttitleunnamed",
            {"agent_list": _c11_list([
                _c11_ent("wX", "t1", "p5", title="Proj")]),
             "pane_layout": _c11_layout("p5", 140)},
            sock_rel="xdg/herdr/herdr.sock")
        xdg = os.path.join(tmp, "c11-defaulttitleunnamed", "xdg")
        cl = spawn(_c11_env(bindir, "", binpath=fake, with_sock=False,
                            xdg=xdg))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-dtun",
                                              name="Alpha"), 1)
        assert "wX:t1:p5" not in lines[0], lines[0]
        assert _c11_calls(counter) == 1, _c11_calls(counter)

    def _c11_s_explicittitlemismatch():
        fake, sock, counter, bindir = _c11_herdr(
            "explicittitlemismatch",
            {"agent_list": _c11_list([
                _c11_ent("wX", "t1", "p5", title="Beta | Proj")]),
             "pane_layout": _c11_layout("p5", 140)})
        cl = spawn(_c11_env(bindir, sock, binpath=fake))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-etmm",
                                              name="Alpha"), 1)
        assert "wX:t1:p5" in lines[0], lines[0]
        assert _c11_calls(counter) == 2, _c11_calls(counter)

    def _c11_s_defaulttitleemptyprefix():
        fake, sock, counter, bindir = _c11_herdr(
            "defaulttitleemptyprefix",
            {"agent_list": _c11_list([
                _c11_ent("w1", "t1", "p1", title="Alpha | Proj"),
                _c11_ent("w2", "t2", "p2", title="   | Proj")]),
             "pane_layout": _c11_layout("p1", 140)},
            sock_rel="xdg/herdr/herdr.sock")
        xdg = os.path.join(tmp, "c11-defaulttitleemptyprefix", "xdg")
        cl = spawn(_c11_env(bindir, "", binpath=fake, with_sock=False,
                            xdg=xdg))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-dte",
                                              name="Alpha"), 1)
        assert "w1:t1:p1" not in lines[0] and "w2:t2:p2" not in lines[0], \
            lines[0]
        assert _c11_calls(counter) == 1, _c11_calls(counter)

    def _c11_s_explicittitleemptyprefix():
        fake, sock, counter, bindir = _c11_herdr(
            "explicittitleemptyprefix",
            {"agent_list": _c11_list([
                _c11_ent("w1", "t1", "p1", title="Alpha | Proj"),
                _c11_ent("w2", "t2", "p2", title="   | Proj")]),
             "pane_layout": _c11_layout("p1", 140)})
        cl = spawn(_c11_env(bindir, sock, binpath=fake))
        _t, lines, _x = _c11_read(cl, _c11_mk(wren_cwd, tid="c11-ete",
                                              name="Alpha"), 1)
        assert "w1:t1:p1" in lines[0], lines[0]
        assert _c11_calls(counter) == 2, _c11_calls(counter)

    _c11_case("defaulttitleemptyprefix", _c11_s_defaulttitleemptyprefix)
    _c11_case("explicittitleemptyprefix", _c11_s_explicittitleemptyprefix)
    _c11_case("defaulttitle", _c11_s_defaulttitle)
    _c11_case("defaulttitleconflict", _c11_s_defaulttitleconflict)
    _c11_case("defaulttitleunnamed", _c11_s_defaulttitleunnamed)
    _c11_case("explicittitlemismatch", _c11_s_explicittitlemismatch)
    _c11_case("defaultxdg", _c11_s_defaultxdg)
    _c11_case("defaulthome", _c11_s_defaulthome)
    _c11_case("staleenv", _c11_s_staleenv)
    _c11_case("sessionnoprobe", _c11_s_sessionnoprobe)
    _c11_case("xdgprecedence", _c11_s_xdgprecedence)
    _c11_case("unique", _c11_s_unique)
    _c11_case("realids", _c11_s_realids)
    _c11_case("multi", _c11_s_multi)
    _c11_case("unnamed", _c11_s_unnamed)
    _c11_case("zero", _c11_s_zero)
    _c11_case("snapcwd", _c11_s_snapcwd)
    _c11_case("timeout", _c11_s_timeout)
    _c11_case("width65", _c11_s_width65)
    _c11_case("width66", _c11_s_width66)
    _c11_case("clip", _c11_s_clip)
    _c11_case("layoutfail", _c11_s_layoutfail)
    _c11_case("nosocket", _c11_s_nosocket)
    _c11_case("binfallback", _c11_s_binfallback)
    if c11_fail:
        raise AssertionError("C11 herdr failures: " + "; ".join(c11_fail))


def run_mode(mode):
    tmp = tempfile.mkdtemp(prefix="wren-codex-test-")
    failures = []
    clients = []
    guard = None
    try:
        home = os.path.join(tmp, "home")
        codex_home = os.path.join(tmp, "codex-home")
        os.makedirs(home)
        os.makedirs(codex_home)
        script = os.path.join(tmp, "wren-codex.py")
        shutil.copy2(PAYLOAD, script)
        env = dict(os.environ)
        for key in list(env):
            if (key.startswith("HERDR_") or key.startswith("WREN_")
                    or key == "XDG_CONFIG_HOME"):
                env.pop(key, None)
        env["HOME"] = home
        env["CODEX_HOME"] = codex_home
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        guard = Guard(script)

        def spawn(child_env):
            client = Client(guard, script, child_env)
            clients.append(client)
            return client

        try:
            if mode == "protocol":
                test_protocol(spawn(env), home)
            elif mode == "ui":
                test_ui(spawn(env), home)
            elif mode == "render":
                test_render(spawn, env, home, tmp, script)
            elif mode == "metrics":
                test_metrics(spawn, env, home, tmp, script)
            elif mode == "install":
                test_install(spawn, env, home, tmp, script)
            elif mode == "signals":
                test_signals(spawn, env, home, tmp, script)
            else:
                test_bench(spawn, env, home, tmp, script)
        except AssertionError as exc:
            failures.append(str(exc))
        finally:
            for idx, client in enumerate(clients):
                try:
                    fin = client.finish()
                except Exception as exc:
                    failures.append("client %d finish failed: %s" % (idx, exc))
                    continue
                if fin["timed_out"]:
                    failures.append("client %d did not exit" % idx)
                if fin["rc"] != 0:
                    failures.append("client %d rc=%r" % (idx, fin["rc"]))
                if fin["stderr"]:
                    failures.append("client %d stderr=%r" % (idx, fin["stderr"]))
                if fin["extra"]:
                    failures.append("client %d extra stdout=%r"
                                    % (idx, fin["extra"]))
    finally:
        if guard is not None:
            if not guard.evidence():
                failures.append("residual children or new zombies detected")
        shutil.rmtree(tmp, ignore_errors=True)
    if failures:
        raise AssertionError("; ".join(failures))
    print("PASS --%s" % mode)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--protocol", action="store_true")
    ap.add_argument("--ui", action="store_true")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--metrics", action="store_true")
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--signals", action="store_true")
    ap.add_argument("--bench", action="store_true")
    args = ap.parse_args()
    modes = []
    if args.protocol:
        modes.append("protocol")
    if args.ui:
        modes.append("ui")
    if args.render:
        modes.append("render")
    if args.metrics:
        modes.append("metrics")
    if args.install:
        modes.append("install")
    if args.signals:
        modes.append("signals")
    if args.bench:
        modes.append("bench")
    if not modes:
        ap.error("choose --protocol, --ui, --render, --metrics, --install, "
                 "--signals and/or --bench")
    try:
        for mode in modes:
            run_mode(mode)
    except AssertionError as exc:
        print("FAIL: %s" % exc)
        return 1
    except Exception as exc:
        print("FAIL: %s: %s" % (type(exc).__name__, exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
