#!/usr/bin/env python3
"""wren statusline provider for Codex CLI (newline-delimited MCP over stdio).

Codex 0.177 exposes a statusline through an experimental MCP provider:
`tools/list` advertises one `statusline` entrypoint and `resources/read`
receives the current snapshot in `_meta["com.openai/codex-statusline-state"]`.
The reply is a JSON UI tree limited to two rows.

Protocol errors (parse/invalid request/unknown method/bad parameters) become
JSON-RPC errors; any data fault is swallowed and produces the previous tree or
the minimal two-line tree instead. stdout carries only JSON-RPC replies and
every reply is flushed. stdin EOF and a broken stdout pipe exit with rc=0.
"""
import json
import os
import re
import sys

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

_ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"              # CSI
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"   # OSC
    r"|\x1b[PX^_][^\x1b]*(?:\x1b\\)"        # DCS / SOS / PM / APC
    r"|\x1b[@-Z\\-_]?"                      # other ESC sequences / lone ESC
)
_LINE_BREAKS = "\r\n\t\v\f  "
_LAST_TREE = None


def _clean_text(value):
    """Strip ANSI/control characters and flatten line breaks. Non-strings are
    missing values."""
    if not isinstance(value, str):
        return None
    text = _ANSI_RE.sub("", value)
    out = []
    for ch in text:
        if ch in _LINE_BREAKS:
            out.append(" ")
        elif ord(ch) < 0x20 or 0x7f <= ord(ch) <= 0x9f:
            continue
        else:
            out.append(ch)
    return "".join(out).strip()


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


def _fold_home(path):
    try:
        home = os.path.expanduser("~")
    except Exception:
        home = ""
    home = home.rstrip("/") if home and home != "~" else ""
    if home and (path == home or path.startswith(home + "/")):
        return "~" + path[len(home):]
    return path


def _text_node(parts, color):
    return {
        "type": "text",
        "props": {"maxLines": 1, "color": color},
        "children": [p for p in parts if p != ""],
    }


def _build_tree(cwd, model, reasoning):
    line1 = [cwd, " ", "codex"]
    line2 = [model]
    if reasoning:
        line2 += [" · ", reasoning]
    return {
        "type": "col",
        "props": {"gap": 0},
        "children": [
            {
                "type": "row",
                "props": {"gap": 0, "wrap": "nowrap"},
                "children": [_text_node(line1, "status-path")],
            },
            {
                "type": "row",
                "props": {"gap": 0, "wrap": "nowrap"},
                "children": [_text_node(line2, "status-model")],
            },
        ],
    }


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


def _copy_tree(tree):
    return json.loads(json.dumps(tree, ensure_ascii=False))


def _string_leaves(node, acc):
    """Collect (container, key) pairs for every rendered text leaf: strings
    inside an element's `children` arrays. Structural strings such as `type`
    and `props.color` are never collected and never clipped."""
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
    """Return (non_null_nodes, max_depth). Dict values count as nodes; strings
    are leaves; null values are ignored."""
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
    """Clip string leaves so the hard limits hold, falling back to the minimal
    tree only if the fixed shape itself cannot satisfy them."""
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


def render_snapshot(state):
    """Render a snapshot dict; None means the snapshot is missing required
    fields or has wrong types (caller falls back to the minimal tree)."""
    if not isinstance(state, dict):
        raise TypeError("snapshot is not an object")
    thread = state.get("thread")
    if not isinstance(thread, dict):
        return None
    workspace = thread.get("workspace")
    model_obj = thread.get("model")
    if not isinstance(workspace, dict) or not isinstance(model_obj, dict):
        return None
    cwd = _clean_text(workspace.get("cwd"))
    model = _clean_text(model_obj.get("display_name"))
    if not cwd or not model:
        return None
    reasoning = _clean_text(model_obj.get("reasoning_level"))
    if not reasoning:
        reasoning = _clean_text(thread.get("reasoning_level"))
    cwd = _clip_utf8(_fold_home(cwd), MAX_FIELD_BYTES)
    model = _clip_utf8(model, MAX_FIELD_BYTES)
    reasoning = _clip_utf8(reasoning or "", MAX_FIELD_BYTES)
    return _enforce_limits(_build_tree(cwd, model, reasoning or None))


def render_from_meta(meta):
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
        tree = render_snapshot(state)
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
        meta = params.get("_meta")
        try:
            tree = render_from_meta(meta)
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


def _silence_stdout():
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 1)
        os.close(devnull)
    except Exception:
        pass


def main():
    out = getattr(sys.stdout, "buffer", sys.stdout)
    for line in sys.stdin.buffer:
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            request = json.loads(line.decode("utf-8"))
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
    try:
        rc = main()
    except BrokenPipeError:
        _silence_stdout()
        rc = 0
    except KeyboardInterrupt:
        rc = 0
    try:
        sys.stdout.flush()
    except Exception:
        _silence_stdout()
    sys.exit(rc)
