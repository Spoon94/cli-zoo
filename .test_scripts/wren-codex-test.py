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
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAYLOAD = os.path.join(ROOT, "zoo-scripts", "wren", "wren-codex.py")

URI = "ui://wren-statusline/footer"
STATE_META_KEY = "com.openai/codex-statusline-state"
MAX_TREE_BYTES = 64 * 1024
MAX_LEAF_BYTES = 16 * 1024
MAX_NODES = 256
MAX_DEPTH = 16
ALLOWED_COLORS = frozenset((
    "primary", "surface", "accent",
    "black", "red", "green", "yellow", "blue", "magenta", "cyan", "white",
    "status-model", "status-path", "status-branch", "status-state",
    "status-usage", "status-limit", "status-metadata", "status-mode",
    "status-thread", "status-progress",
))
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def ps_rows():
    """Process table via ps (short-lived, not a payload child)."""
    r = subprocess.run(["ps", "-axww", "-o", "stat=,pid=,ppid=,args="],
                       capture_output=True, text=True, timeout=10)
    rows = []
    for line in r.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            rows.append({"stat": parts[0], "pid": int(parts[1]),
                         "ppid": int(parts[2]), "args": parts[3]})
    return rows


def zombie_pids(rows):
    return {row["pid"] for row in rows if row["stat"].startswith("Z")}


class Guard:
    """Owns payload children and checks ps evidence after a mode finishes."""

    def __init__(self, marker):
        self.marker = marker
        self.baseline = zombie_pids(ps_rows())
        self.children = []

    def spawn(self, argv, env):
        p = subprocess.Popen(argv, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=env, start_new_session=True)
        self.children.append(p)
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
        new_z = sorted(after_z - self.baseline)
        alive = [p.pid for p in self.children if p.poll() is None]
        ok = not marker_rows and not new_z and not alive
        print("EVIDENCE: residual child processes=%d (marker=%s); "
              "new zombies=%d (baseline zombies=%d, after=%d)"
              % (len(marker_rows), self.marker, len(new_z),
                 len(self.baseline), len(after_z)))
        if new_z:
            print("EVIDENCE-DETAIL: new zombie pids=%s" % new_z)
        if marker_rows:
            print("EVIDENCE-DETAIL: residual pids=%s"
                  % [r["pid"] for r in marker_rows])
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


def snapshot(cwd, model, reasoning=None):
    m = {"display_name": model}
    if reasoning is not None:
        m["reasoning_level"] = reasoning
    return {"thread": {"workspace": {"cwd": cwd}, "model": m}}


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
            assert ch not in "\r\n\t  ", \
                "line break not flattened in tree text"
    for color in colors:
        assert color in ALLOWED_COLORS or HEX_COLOR_RE.match(color or ""), \
            "disallowed color %r" % (color,)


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
    assert lines[0] == "~/project/demo codex", "line1=%r" % (lines[0],)
    assert "Test Model" in lines[1] and "high" in lines[1]
    assert " · " in lines[1]

    # without reasoning, line2 is just the model
    snap2 = snapshot(os.path.join(home, "work"), "Solo Model")
    r = client.request(read_result(2, {"uri": URI,
                                       "_meta": {STATE_META_KEY: snap2}}))
    _tree, lines2, _text = tree_from_reply(r, "no reasoning")
    assert lines2[0] == "~/work codex"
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


def run_mode(mode):
    tmp = tempfile.mkdtemp(prefix="wren-codex-test-")
    failures = []
    guard = None
    client = None
    try:
        home = os.path.join(tmp, "home")
        codex_home = os.path.join(tmp, "codex-home")
        os.makedirs(home)
        os.makedirs(codex_home)
        script = os.path.join(tmp, "wren-codex.py")
        shutil.copy2(PAYLOAD, script)
        env = dict(os.environ)
        env["HOME"] = home
        env["CODEX_HOME"] = codex_home
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.pop("WREN_CACHE_DIR", None)
        guard = Guard(script)
        client = Client(guard, script, env)
        try:
            if mode == "protocol":
                test_protocol(client, home)
            else:
                test_ui(client, home)
            fin = client.finish()
            if fin["timed_out"]:
                raise AssertionError("payload did not exit after stdin EOF")
            if fin["rc"] != 0:
                raise AssertionError("payload rc=%r" % (fin["rc"],))
            if fin["stderr"]:
                raise AssertionError("payload wrote stderr: %r" % (fin["stderr"],))
            if fin["extra"]:
                raise AssertionError("unexpected extra stdout: %r" % (fin["extra"],))
        except AssertionError as exc:
            failures.append(str(exc))
        finally:
            if client.p.poll() is None:
                try:
                    client.finish()
                except Exception:
                    pass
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
    args = ap.parse_args()
    modes = []
    if args.protocol:
        modes.append("protocol")
    if args.ui:
        modes.append("ui")
    if not modes:
        ap.error("choose --protocol and/or --ui")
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
