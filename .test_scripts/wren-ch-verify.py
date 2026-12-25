#!/usr/bin/env python3
"""wren CH verifier — independent reference (G1.5 D1/D2/D5) vs the five payloads.

Modes:
  --fixtures            offline fixtures; exits non-zero while payloads are unfixed
  --fixtures --case X   filter by case-name substring
  --live                read-only scan of real local sessions (cc/qc/agy/pi; oc SKIP)

The reference formula (D1): CH = cache_read / prompt, prompt =
input + cache_read + cache_creation for Anthropic-style hosts, or
input_tokens alone for qoder (its input includes cache). A request is
"valid" per host rules below. Display (D2): show CH only when the
selected prompt > 0 and the session has any cache read/write; when the
selected cache_read == 0 show CH0.00%, otherwise compute. Values are
clamped to [0, 100] and rounded half-even to two decimals (D5).
"""
import argparse
import glob
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WREN = os.path.join(ROOT, "zoo-scripts", "wren")
FIXTURES = os.path.join(ROOT, ".test_scripts", "wren-ch-fixtures")
TOL = 0.01
ANSI = re.compile(r"\x1b\[[0-9;]*m")
CH_RE = re.compile(r"CH([0-9]+(?:\.[0-9]+)?)%")


# ---------------------------------------------------------------- reference

def q2(x):
    """Two decimals, half-even (Python round is banker's rounding)."""
    return float(round(x + 1e-12, 2))


def clamp(x):
    return max(0.0, min(100.0, float(x)))


def ref_value(inp, cr, cw, includes_cache):
    prompt = inp if includes_cache else inp + cr + cw
    if prompt > 0 and cr > 0:
        return clamp(q2(cr / prompt * 100.0))
    return None


def ref_display(inp, cr, cw, includes_cache, session_cr, session_cw,
                last_cr, last_cw):
    """D2 single-line rule, returns None (hidden) or the displayed number."""
    prompt = inp if includes_cache else inp + cr + cw
    show = prompt > 0 and (session_cr + session_cw + last_cr + last_cw) > 0
    if not show:
        return None
    if last_cr == 0:
        return 0.0
    v = ref_value(inp, cr, cw, includes_cache)
    return v


def mid_sum(records, key):
    return sum(max(0, int(r.get(key) or 0)) for r in records)


def select_cc(records):
    for r in reversed(records):
        if r.get("sidechain") or r.get("synthetic") or r.get("api_error"):
            continue
        if r.get("unmetered"):
            continue
        if (r.get("input", 0) + r.get("cr", 0) + r.get("cw", 0)) > 0:
            return r
    return None


def select_pi(records):
    for r in reversed(records):
        if r.get("stop_reason") in ("aborted", "error"):
            continue
        if (r.get("input", 0) + r.get("cr", 0) + r.get("cw", 0)) > 0:
            return r
    return None


def select_qc(records):
    for r in reversed(records):
        if r.get("input", 0) > 0:
            return r
    return None


def select_agy(records):
    for r in reversed(records):
        if r.get("input", 0) + r.get("cr", 0) > 0:
            return r
    return None


def select_oc(records):
    for r in reversed(records):
        if (r.get("input", 0) + r.get("cr", 0) + r.get("cw", 0)) > 0:
            return r
    return None


def reference_for(host, records):
    """Independent D1/D2 reference for a host's request list."""
    if host == "qc":
        last = select_qc(records)
        includes = True
        if last is None:
            return None, False
        sc = mid_sum(records, "cr")
        sw = mid_sum(records, "cw")
        return (ref_display(last["input"], last["cr"], last["cw"], includes,
                            sc, sw, last["cr"], last["cw"]), True)
    if host in ("cc", "pi"):
        last = select_cc(records) if host == "cc" else select_pi(records)
    elif host == "agy":
        last = select_agy(records)
    else:  # oc
        last = select_oc(records)
    if last is None:
        return None, False
    sc = mid_sum(records, "cr")
    sw = mid_sum(records, "cw")
    return (ref_display(last["input"], last["cr"], last["cw"], False,
                        sc, sw, last["cr"], last["cw"]), True)


# ---------------------------------------------------------------- transcript builders

def build_cc(records):
    out = []
    for i, r in enumerate(records):
        if r.get("compaction"):
            out.append({"type": "system", "subtype": "compact_boundary",
                        "compactMetadata": {"trigger": "manual",
                                            "postTokens": r.get("post_tokens", 0)},
                        "content": "compacted"})
            continue
        content = [{"type": "text", "text": r.get("text") or "ok"}]
        model = "<synthetic>" if r.get("synthetic") else "m"
        msg = {"id": r.get("id") or "msg_%d" % i, "model": model,
               "role": "assistant", "content": content,
               "usage": {"input_tokens": r.get("input", 0),
                         "output_tokens": r.get("output", 0),
                         "cache_read_input_tokens": r.get("cr", 0),
                         "cache_creation_input_tokens": r.get("cw", 0)}}
        entry = {"type": "assistant", "message": msg,
                 "isSidechain": bool(r.get("sidechain"))}
        if r.get("api_error"):
            entry["isApiErrorMessage"] = True
        if r.get("unmetered"):
            entry["isUnmetered"] = True
        out.append(entry)
    return out


def build_qc(records):
    out = []
    for r in records:
        if r.get("compaction"):
            out.append({"type": "system", "subtype": "compact_boundary",
                        "compactMetadata": {"trigger": "manual",
                                            "postTokens": r.get("post_tokens", 0)}})
            continue
        u = {"input_tokens": r.get("input", 0),
             "output_tokens": r.get("output", 0),
             "cache_read_input_tokens": r.get("cr", 0),
             "cache_creation_input_tokens": r.get("cw", 0),
             "context_usage_ratio": (r.get("input", 0) / 1000000.0)}
        out.append({"type": "assistant", "message": {"role": "assistant",
                                                     "usage": u}})
    return out


def build_agy(records):
    out = []
    for i, r in enumerate(records):
        out.append({"step_index": i + 1, "source": "MODEL",
                    "type": "PLANNER_RESPONSE", "status": "DONE",
                    "created_at": "2026-01-01T00:00:%02dZ" % (i + 1),
                    "model": "m", "input_tokens": r.get("input", 0),
                    "output_tokens": r.get("output", 0),
                    "cache_read_tokens": r.get("cr", 0), "content": "x"})
    return out


def build_pi(records):
    out = []
    for i, r in enumerate(records):
        msg = {"role": "assistant", "model": "m",
               "stopReason": r.get("stop_reason", "stop"),
               "usage": {"input": r.get("input", 0),
                         "output": r.get("output", 0),
                         "cacheRead": r.get("cr", 0),
                         "cacheWrite": r.get("cw", 0),
                         "totalTokens": (r.get("input", 0) + r.get("output", 0)
                                         + r.get("cr", 0) + r.get("cw", 0))}}
        if r.get("error"):
            msg["errorMessage"] = r["error"]
        out.append({"type": "message", "id": "e%d" % i,
                    "parentId": ("e%d" % (i - 1)) if i else None,
                    "message": msg})
    return out


def write_lines(path, rows):
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- runners

def line2_of(stdout):
    lines = ANSI.sub("", stdout).rstrip("\n").split("\n")
    return lines[1] if len(lines) > 1 else ""


def displayed_ch(stdout):
    m = CH_RE.search(line2_of(stdout))
    return float(m.group(1)) if m else None


CTX_RE = re.compile(r"(?<!CH)(?<![0-9.])([0-9]+(?:\.[0-9]+)?)%(?:/[^ |]+)?")


def ctx_token(line):
    """行2 的 ctx 记号原文（数值 + 可选 /窗口），如 2.62%/1M 或 22.00%。"""
    for m in CTX_RE.finditer(line):
        if m.start() >= 2 and line[m.start() - 2:m.start()] == "CH":
            continue
        return m.group(0)
    return None


def displayed_ctx(stdout):
    """行2 的 ctx% 数值（宽档文本，如 2.62%/1M 或无窗口的 22.00%）。"""
    tok = ctx_token(line2_of(stdout))
    return float(CTX_RE.match(tok).group(1)) if tok else None


def _pos(v):
    return (v if isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v) and v > 0 else 0)


def fmt_win(n):
    n = _pos(n)
    if n <= 0:
        return ""
    if n < 1_000_000:
        k = round(n / 1000)
        return ("%sM" % ("%.1f" % (n / 1_000_000))) if k >= 1000 else "%dK" % k
    m = n / 1_000_000
    return "%dM" % m if m == int(m) else "%.1fM" % m


def last_prompt(host, records):
    if host == "qc":
        r = select_qc(records)
        return (r["input"] or 0) if r else 0
    if host == "agy":
        r = select_agy(records)
        return ((r["input"] or 0) + (r["cr"] or 0)) if r else 0
    r = select_cc(records)
    return ((r["input"] or 0) + (r["cr"] or 0) + (r["cw"] or 0)) if r else 0


def ref_ctx(host, records, native, post_tokens):
    """D9：最近一次有效请求的 prompt ÷ 窗口；回退顺序 cc/qc/agy 各自裁定。
    返回 (值或 None, 是否 used_percentage 兜底)。"""
    cu = native.get("current_usage") if isinstance(native.get("current_usage"), dict) else {}
    prompt3 = (_pos(cu.get("input_tokens")) + _pos(cu.get("cache_read_input_tokens"))
               + _pos(cu.get("cache_creation_input_tokens")))
    pct = native.get("used_percentage")
    pct = pct if isinstance(pct, (int, float)) and not isinstance(pct, bool) else None
    window = _pos(native.get("context_window_size"))
    if host == "cc":
        prompt = prompt3 or _pos(post_tokens) or last_prompt("cc", records)
        if not prompt:
            return None, False          # cc 不读 used_percentage：无 token 即隐藏
        fallback = False
    elif host == "qc":
        prompt = (_pos(native.get("total_input_tokens")) or _pos(post_tokens)
                  or last_prompt("qc", records))
        fallback = False
        if not prompt and pct is not None:
            return clamp(q2(pct)), True
        if window <= 0:
            # wren-qc.py 495：无窗口时按模型名猜（[1m] → 1M，否则 200K）
            window = 1_000_000 if "[1m]" in str(native.get("model_name", "m")) else 200_000
    else:  # agy
        prompt = prompt3 or last_prompt("agy", records)
        fallback = False
        if not prompt and pct is not None:
            return clamp(q2(pct)), True
    if prompt and window > 0:
        return clamp(q2(prompt / window * 100.0)), fallback
    if pct is not None:
        return clamp(q2(pct)), True
    return None, False


def ref_ctx_text(value, fallback, pct, window):
    if value is None:
        return ""
    if _pos(window) <= 0:
        return "%.2f%%" % value
    if fallback and isinstance(pct, int) and not isinstance(pct, bool):
        return "%d%%/%s" % (pct, fmt_win(window))
    return "%.2f%%/%s" % (value, fmt_win(window))


def cache_path(cache_dir, host, transcript):
    h = hashlib.sha1(transcript.encode()).hexdigest()[:16]
    return os.path.join(cache_dir, "%s-%s.json" % (host, h))


def run_py_host(host, payload, transcript, workdir, env_extra=None):
    script = {"cc": "wren-cc.py", "qc": "wren-qc.py",
              "agy": "wren-agy.py"}[host]
    cache = os.path.join(workdir, "cache-" + host)
    os.makedirs(cache, exist_ok=True)
    env = {k: v for k, v in os.environ.items()
           if k not in ("COLUMNS", "NO_COLOR", "HERDR_WORKSPACE_ID",
                        "HERDR_TAB_ID", "HERDR_PANE_ID")}
    env.update({"NO_COLOR": "1", "COLUMNS": "200", "WREN_CACHE_DIR": cache})
    env.update(env_extra or {})
    exists = bool(transcript) and os.path.isfile(transcript)
    size = os.path.getsize(transcript) if exists else 0
    out = ""
    for _ in range(80):
        r = subprocess.run([sys.executable, os.path.join(WREN, script)],
                           input=json.dumps(payload).encode(),
                           capture_output=True, env=env, timeout=60)
        out = r.stdout.decode("utf-8", "replace")
        if not exists:
            break
        try:
            off = json.load(open(cache_path(cache, host, transcript))).get("offset")
        except Exception:
            off = None
        if off == size:
            break
    return out


def ensure_pi_harness(workdir):
    d = os.path.join(workdir, "pi")
    if os.path.isdir(d):
        return d
    os.makedirs(d)
    with open(os.path.join(d, "tui-stub.mjs"), "w") as fh:
        fh.write('''const ANSI=/\\x1b\\[[0-9;]*m/g;
const isWide=(cp)=>(cp>=0x1100&&cp<=0x115f)||(cp>=0x2e80&&cp<=0xa4cf)||(cp>=0xac00&&cp<=0xd7a3)||(cp>=0xf900&&cp<=0xfaff)||(cp>=0xfe30&&cp<=0xfe6f)||(cp>=0xff00&&cp<=0xff60)||(cp>=0xffe0&&cp<=0xffe6)||(cp>=0x1f300&&cp<=0x1f64f)||(cp>=0x20000&&cp<=0x3fffd);
const cw=(ch)=>isWide(ch.codePointAt(0))?2:1;
export const visibleWidth=(s)=>{let w=0;for(const ch of String(s).replace(ANSI,""))w+=cw(ch);return w;};
export const truncateToWidth=(s,w)=>{if(visibleWidth(s)<=w)return s;let o="",c=0;for(const ch of String(s).replace(ANSI,"")){const x=cw(ch);if(c+x>w)break;o+=ch;c+=x;}return o;};
''')
    with open(os.path.join(d, "loader.mjs"), "w") as fh:
        fh.write('import { pathToFileURL } from "node:url";\n'
                 'export async function resolve(spec, ctx, next) {'
                 ' if (spec === "@earendil-works/pi-tui")'
                 ' return { url: pathToFileURL(process.env.TUI_STUB).href, shortCircuit: true };'
                 ' return next(spec, ctx); }\n')
    with open(os.path.join(d, "register.mjs"), "w") as fh:
        fh.write('import { register } from "node:module";\n'
                 'import { pathToFileURL } from "node:url";\n'
                 'import { fileURLToPath } from "node:url";\n'
                 'import { dirname, join } from "node:path";\n'
                 'register(pathToFileURL(join(dirname(fileURLToPath(import.meta.url)), "loader.mjs")).href);\n')
    with open(os.path.join(d, "harness.mjs"), "w") as fh:
        fh.write('''import { pathToFileURL } from "node:url";
import { readFileSync } from "node:fs";
const mod = await import(pathToFileURL(process.env.WREN_TS).href);
const handlers = []; let footerFactory = null;
const ui = { setFooter: (fn) => { footerFactory = fn; }, notify: () => {} };
const pi = { registerCommand: () => {}, on: (ev, fn) => handlers.push([ev, fn]), ui };
mod.default(pi);
const branch = JSON.parse(readFileSync(process.env.BRANCH_FILE, "utf8"));
const ctx = { sessionManager: { getBranch: () => branch },
  model: { name: "m", contextWindow: 1000000 }, thinkingLevel: "high",
  getContextUsage: () => (process.env.CTX_USAGE ? JSON.parse(process.env.CTX_USAGE) : { tokens: 1000, contextWindow: 1000000, percent: 0.5 }), ui };
await handlers.find((h) => h[0] === "session_start")[1]({}, ctx);
const theme = { fg: (_c, s) => s, getColorMode: () => "none" };
const footer = footerFactory({ requestRender: () => {} }, theme,
  { getGitBranch: () => null, onBranchChange: () => () => {} });
process.stdout.write(footer.render(Number(process.env.WIDTH || 200)).join("\\n"));
process.exit(0);
''')
    return d


def run_pi(branch, workdir, ctx_usage=None):
    d = ensure_pi_harness(workdir)
    bf = os.path.join(d, "branch.json")
    with open(bf, "w", encoding="utf-8") as fh:
        json.dump(branch, fh, ensure_ascii=False)
    env = {k: v for k, v in os.environ.items()
           if k not in ("COLUMNS", "NO_COLOR")}
    env.update({"NO_COLOR": "1", "WIDTH": "200", "BRANCH_FILE": bf,
                "CTX_USAGE": json.dumps(ctx_usage) if ctx_usage is not None else "null",
                "WREN_TS": os.path.join(WREN, "wren-pi.ts"),
                "TUI_STUB": os.path.join(d, "tui-stub.mjs")})
    r = subprocess.run(["node", "--import", os.path.join(d, "register.mjs"),
                        os.path.join(d, "harness.mjs")],
                       cwd=d, env=env, capture_output=True, text=True, timeout=120)
    return r.stdout


def ensure_oc_harness(workdir):
    d = os.path.join(workdir, "oc")
    if os.path.isdir(d):
        return d
    os.makedirs(d)
    with open(os.path.join(d, "render.mjs"), "w") as fh:
        fh.write('''import { readFileSync } from "node:fs";
const mod = await import(process.env.WREN_TS);
const input = JSON.parse(readFileSync(process.env.OC_INPUT, "utf8"));
const lines = mod.buildLines(input);
process.stdout.write(lines.map((l) => l.map((s) => s.text).join("")).join("\\n"));
''')
    return d


def run_oc(oc_input, workdir):
    d = ensure_oc_harness(workdir)
    p = os.path.join(d, "input.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(oc_input, fh, ensure_ascii=False)
    env = {k: v for k, v in os.environ.items() if k != "NO_COLOR"}
    env.update({"NO_COLOR": "1", "WREN_TS": os.path.join(WREN, "wren-oc.ts"),
                "OC_INPUT": p})
    r = subprocess.run(["node", os.path.join(d, "render.mjs")], cwd=d,
                       env=env, capture_output=True, text=True, timeout=60)
    return r.stdout


def oc_input_from(records, last, ctx=None):
    inp = sum(max(0, r.get("input", 0)) for r in records)
    out = sum(max(0, r.get("output", 0)) for r in records)
    cr = sum(max(0, r.get("cr", 0)) for r in records)
    cw = sum(max(0, r.get("cw", 0)) for r in records)
    data = {
        "width": 200, "cwd": "/tmp", "home": "/home/u", "branch": None,
        "head": "", "ab": "", "added": 0, "modified": 0, "deleted": 0,
        "herdr": "", "durationMs": None,
        "inputTokens": inp, "outputTokens": out, "cacheRead": cr,
        "cacheWrite": cw, "compactions": 0,
        "ctxPercent": (ctx or {}).get("ctxPercent"),
        "ctxWindow": (ctx or {}).get("ctxWindow", 1000000),
        "model": "m", "thinking": "",
        "ttftMs": None,
    }
    if last is not None:
        data.update({"lastInputTokens": last["input"],
                     "lastCacheRead": last["cr"],
                     "lastCacheWrite": last["cw"]})
    return data


# ---------------------------------------------------------------- fixtures

def case(name, host, records, ref_host=None, oc_last=None, **kw):
    return {"name": name, "host": host, "records": records,
            "ref_host": ref_host or host, "oc_last": oc_last, **kw}


def fixtures():
    cases = []
    # ---- cc
    cases += [
        case("cc-regular", "cc", [
            {"input": 1000, "output": 10, "cr": 500, "cw": 0},
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}]),
        case("cc-cr0-show", "cc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0},
            {"input": 500, "output": 5, "cr": 0, "cw": 0}]),
        case("cc-high-cache-creation", "cc", [
            {"input": 1000, "output": 10, "cr": 500, "cw": 500}]),
        case("cc-compaction", "cc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0},
            {"compaction": True},
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}]),
        case("cc-synthetic-last", "cc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0},
            {"input": 0, "output": 0, "cr": 0, "cw": 0, "synthetic": True,
             "api_error": True}]),
        case("cc-sidechain-last", "cc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0},
            {"input": 1000, "output": 10, "cr": 100, "cw": 0,
             "sidechain": True}]),
        case("cc-native-vs-transcript", "cc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            native=True),
        case("cc-old-cache", "cc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            stale_cache=True),
        case("ctx-cc-native", "cc", [],
             native_ctx={"current_usage": {"input_tokens": 1000,
                                           "cache_read_input_tokens": 900,
                                           "cache_creation_input_tokens": 0},
                         "context_window_size": 200000},
             ctx_check=True, ctx_text="0.95%/200K"),
        case("ctx-cc-transcript", "cc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            native_ctx={"context_window_size": 200000},
            ctx_check=True, ctx_text="0.95%/200K"),
        case("ctx-cc-clamp", "cc", [
            {"input": 1011990, "output": 10, "cr": 0, "cw": 0}],
            native_ctx={"context_window_size": 1000000},
            ctx_check=True, ctx_text="100.00%/1M"),
        case("ctx-cc-compaction", "cc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0},
            {"compaction": True, "post_tokens": 284200}],
            post_tokens=284200, native_ctx={"context_window_size": 1000000},
            ctx_check=True, ctx_text="28.42%/1M"),
        case("cc-missing-field", "cc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            stale_ver=2, stale_missing="last_cache_w"),
        case("cc-ver-mismatch", "cc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            stale_ver=999),
        case("cc-no-ver", "cc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            stale_cache=True),
    ]
    # ---- qc
    cases += [
        case("qc-regular", "qc", [
            {"input": 1000, "output": 10, "cr": 800, "cw": 0}]),
        case("qc-cr0-show", "qc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0},
            {"input": 500, "output": 5, "cr": 0, "cw": 0}]),
        case("qc-heuristic-crgt-clamp", "qc", [
            {"input": 100, "output": 5, "cr": 150, "cw": 0}]),
        case("qc-native-ignored", "qc", [
            {"input": 1000, "output": 10, "cr": 800, "cw": 0}],
            native=True),
        case("qc-old-cache", "qc", [
            {"input": 1000, "output": 10, "cr": 800, "cw": 0}],
            stale_cache=True),
        case("ctx-qc-exact", "qc", [],
             native_ctx={"total_input_tokens": 26166,
                         "context_window_size": 1000000,
                         "used_percentage": 3},
             ctx_check=True, ctx_text="2.62%/1M"),
        case("ctx-qc-compaction", "qc", [
            {"input": 1000, "output": 10, "cr": 800, "cw": 0},
            {"compaction": True, "post_tokens": 284200}],
            post_tokens=284200, native_ctx={"context_window_size": 1000000},
            ctx_check=True, ctx_text="28.42%/1M"),
        case("ctx-qc-transcript", "qc", [
            {"input": 26166, "output": 10, "cr": 0, "cw": 0}],
            native_ctx={"context_window_size": 1000000},
            ctx_check=True, ctx_text="2.62%/1M"),
        case("ctx-qc-pct-int", "qc", [],
             native_ctx={"used_percentage": 23,
                         "context_window_size": 1000000},
             ctx_check=True, ctx_text="23%/1M", ctx_text_soft=True),
        case("ctx-qc-pct-only", "qc", [],
             native_ctx={"used_percentage": 28.42,
                         "context_window_size": 1000000},
             ctx_check=True, ctx_text="28.42%/1M"),
        case("qc-missing-field", "qc", [
            {"input": 1000, "output": 10, "cr": 800, "cw": 0}],
            stale_ver=1, stale_missing="last_cache_w"),
        case("qc-ver-mismatch", "qc", [
            {"input": 1000, "output": 10, "cr": 800, "cw": 0}],
            stale_ver=999),
        case("qc-no-ver", "qc", [
            {"input": 1000, "output": 10, "cr": 800, "cw": 0}],
            stale_cache=True),
    ]
    # ---- agy
    cases += [
        case("agy-regular", "agy", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}]),
        case("agy-cr0-show", "agy", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0},
            {"input": 500, "output": 5, "cr": 0, "cw": 0}]),
        case("agy-native-vs-transcript", "agy", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            native=True),
        case("agy-old-cache", "agy", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            stale_cache=True),
        case("ctx-agy-usage", "agy", [],
             native_ctx={"current_usage": {"input_tokens": 2173,
                                           "cache_read_input_tokens": 12630,
                                           "cache_creation_input_tokens": 0},
                         "total_input_tokens": 21165,
                         "used_percentage": 2.018451690673828,
                         "context_window_size": 1048576},
             ctx_check=True, ctx_text="1.41%/1.0M"),
        case("ctx-agy-transcript", "agy", [
            {"input": 2173, "output": 10, "cr": 12630, "cw": 0}],
            native_ctx={"context_window_size": 1048576},
            ctx_check=True, ctx_text="1.41%/1.0M"),
        case("ctx-agy-pct-only", "agy", [],
             native_ctx={"used_percentage": 2.02,
                         "context_window_size": 1048576},
             ctx_check=True, ctx_text="2.02%/1.0M"),
        case("ctx-agy-no-win", "agy", [],
             native_ctx={"used_percentage": 22}, no_default_window=True,
             ctx_check=True, ctx_text="22.00%"),
        case("agy-missing-field", "agy", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            stale_ver=1, stale_missing="last_cache_w"),
        case("agy-ver-mismatch", "agy", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            stale_ver=999),
        case("agy-no-ver", "agy", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            stale_cache=True),
        case("agy-path-remap", "agy", [], remap=True),
    ]
    # ---- pi
    cases += [
        case("pi-regular", "pi", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}]),
        case("pi-aborted-last", "pi", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0},
            {"input": 0, "output": 0, "cr": 0, "cw": 0,
             "stop_reason": "aborted", "error": "Request was aborted"}]),
        case("pi-cr0-show", "pi", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0},
            {"input": 500, "output": 5, "cr": 0, "cw": 0}]),
        case("ctx-pi-host", "pi", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            pi_ctx={"tokens": 1900, "contextWindow": 200000, "percent": 0.95},
            ctx_check=True, ctx_text="0.95%/200K"),
    ]
    # ---- oc
    cases += [
        case("oc-regular", "oc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            oc_last={"input": 1000, "output": 10, "cr": 900, "cw": 0}),
        case("oc-last-vs-cumulative", "oc", [
            {"input": 10000, "output": 100, "cr": 5000, "cw": 0},
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            oc_last={"input": 1000, "output": 10, "cr": 900, "cw": 0}),
        case("oc-cr0-show", "oc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0},
            {"input": 500, "output": 5, "cr": 0, "cw": 0}],
            oc_last={"input": 500, "output": 5, "cr": 0, "cw": 0}),
        case("ctx-oc-last", "oc", [
            {"input": 1000, "output": 10, "cr": 900, "cw": 0}],
            oc_last={"input": 1000, "output": 10, "cr": 900, "cw": 0},
            oc_ctx={"ctxPercent": 0.95, "ctxWindow": 200000},
            ctx_check=True, ctx_text="0.95%/200K"),
    ]
    return cases


def pii_findings():
    hits = []
    email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    home = re.compile(r"/Users/[A-Za-z0-9._-]+")
    for dirpath, _dirs, files in os.walk(FIXTURES):
        for fn in files:
            p = os.path.join(dirpath, fn)
            try:
                text = open(p, encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            for m in email.finditer(text):
                if not m.group(0).endswith("@example.com"):
                    hits.append("%s: email %s" % (os.path.relpath(p, ROOT), m.group(0)))
            for m in home.finditer(text):
                hits.append("%s: path %s" % (os.path.relpath(p, ROOT), m.group(0)))
    return hits


# ---------------------------------------------------------------- fixture runner

def run_case(c, workdir):
    host = c["host"]
    records = c["records"]
    ref, has_ref = reference_for(c["ref_host"], records)
    # Per-case isolation: same transcript path + same cache dir across cases
    # would let one case's cache offset/state leak into the next.
    workdir = os.path.join(workdir, re.sub(r"[^A-Za-z0-9_.-]", "_", c["name"]))
    os.makedirs(workdir, exist_ok=True)
    if c.get("remap"):
        return run_remap_case(c, workdir)
    native = c.get("native_ctx") or {}
    ctx_ref = None
    ctx_text = c.get("ctx_text")
    if c.get("ctx_ref") is not None:
        ctx_ref = c["ctx_ref"]
    if host == "pi":
        pctx = c.get("pi_ctx")
        stdout = run_pi(build_pi(records), workdir, pctx)
        shown = displayed_ch(stdout)
        if pctx is not None and pctx.get("percent") is not None:
            ctx_ref = float(pctx["percent"])
            ctx_text = ctx_text or "%.2f%%/%s" % (ctx_ref, fmt_win(pctx.get("contextWindow", 0)))
        else:
            ctx_ref = None
    elif host == "oc":
        last = c.get("oc_last") or select_oc(records)
        octx = c.get("oc_ctx")
        stdout = run_oc(oc_input_from(records, last, octx), workdir)
        shown = displayed_ch(stdout)
        if octx is not None and octx.get("ctxPercent") is not None:
            ctx_ref = float(octx["ctxPercent"])
            ctx_text = ctx_text or "%.2f%%/%s" % (ctx_ref, fmt_win(octx.get("ctxWindow", 0)))
        else:
            ctx_ref = None
    else:
        transcript = os.path.join(workdir, "transcript-%s.jsonl" % host)
        write_lines(transcript, {"cc": build_cc, "qc": build_qc,
                                 "agy": build_agy}[host](records))
        cw = {} if c.get("no_default_window") else {"context_window_size": 1000000}
        cw.update(native)
        payload = {"cwd": "/tmp", "model": {"display_name": "m"},
                   "transcript_path": transcript,
                   "context_window": cw}
        if c.get("ctx_check"):
            ctx_ref, fb = ref_ctx(host, records, native, c.get("post_tokens"))
            ctx_text = ctx_text or ref_ctx_text(ctx_ref, fb, native.get("used_percentage"),
                                                native.get("context_window_size"))
        if c.get("native") and records:
            last = records[-1]
            payload["context_window"]["current_usage"] = {
                "input_tokens": last.get("input", 0),
                "output_tokens": last.get("output", 0),
                "cache_read_input_tokens": last.get("cr", 0),
                "cache_creation_input_tokens": last.get("cw", 0)}
            payload["context_window"]["used_percentage"] = 1.0
        cache = os.path.join(workdir, "cache-" + host)
        os.makedirs(cache, exist_ok=True)
        if c.get("stale_ver") is not None:
            write_stale_cache(host, transcript, cache, records, ver=c["stale_ver"])
            if c.get("stale_missing"):
                cf = cache_path(cache, host, transcript)
                d = json.load(open(cf, encoding="utf-8"))
                d.pop(c["stale_missing"], None)
                with open(cf, "w", encoding="utf-8") as fh:
                    json.dump(d, fh)
        elif c.get("stale_cache"):
            write_stale_cache(host, transcript, cache, records)
        stdout = run_py_host(host, payload, transcript, workdir)
        shown = displayed_ch(stdout)
    ctx_shown = displayed_ctx(stdout) if c.get("ctx_check") else None
    return verdict(c, shown, ref, has_ref, ctx_shown, ctx_ref,
                   line2_of(stdout), ctx_text, c.get("ctx_check", False))


def write_stale_cache(host, transcript, cache, records, ver=None):
    # 字段必须齐全（各宿主 ZERO_STATE 的并集），这样只有 schema_ver
    # 缺失/不匹配这一条能拒绝缓存；否则测到的是「状态字段不全」。
    stale = {"path": transcript, "offset": os.path.getsize(transcript),
             "input_t": 1, "output_t": 0, "cache_r": 100, "cache_w": 0,
             "compactions": 0,
             "triggers": {"auto": 0, "manual": 0, "unknown": 0},
             "last_prompt_tokens": 1000, "last_cache_r": 100,
             "last_cache_w": 0, "first_ts": 1767225600.0, "effort": "",
             "post_tokens": None, "ttft_ms": None, "turn_user_ts": None,
             "turn_first_ts": None, "seen_msgs": {}}
    if ver is not None:
        stale["schema_ver"] = ver
    with open(cache_path(cache, host, transcript), "w", encoding="utf-8") as fh:
        json.dump(stale, fh)
    return stale


def run_remap_case(c, workdir):
    uuid = "00000000-0000-4000-8000-000000000000"
    agy_cfg = os.path.join(workdir, "agy-cfg")
    real = os.path.join(agy_cfg, "brain", uuid, ".system_generated", "logs",
                        "transcript.jsonl")
    os.makedirs(os.path.dirname(real), exist_ok=True)
    shutil.copyfile(os.path.join(FIXTURES, "agy-path-remap", "transcript.jsonl"),
                    real)
    payload = json.load(open(os.path.join(FIXTURES, "agy-path-remap",
                                          "payloads", "payload-null-usage.json")))
    records = [json.loads(x) for x in open(
        os.path.join(FIXTURES, "agy-path-remap", "transcript.jsonl"),
        encoding="utf-8") if x.strip()]
    refs = [{"input": r.get("input_tokens", 0), "output": r.get("output_tokens", 0),
             "cr": r.get("cache_read_tokens", 0), "cw": 0}
            for r in records if r.get("type") == "PLANNER_RESPONSE"]
    ref, has_ref = reference_for("agy", refs)
    stdout = run_py_host("agy", payload, os.path.join(workdir, "missing.jsonl"),
                         workdir, env_extra={"AGY_CONFIG_DIR": agy_cfg})
    shown = displayed_ch(stdout)
    return verdict(c, shown, ref, has_ref)


def verdict(c, shown, ref, has_ref, ctx_shown=None, ctx_ref=None,
            ctx_line="", ctx_text=None, ctx_check=False):
    if ref is None and has_ref is False:
        ok = shown is None
        note = "no valid request -> hidden"
    elif ref is None:
        ok = shown is None
        note = "reference hidden"
    else:
        ok = shown is not None and abs(shown - ref) <= TOL + 1e-9
        note = ""
    if c["name"].startswith("ctx-"):
        ok = True          # ctx 场景只判 ctx，CH 列仅作参考
        note = ""
    if ctx_check:
        if ctx_ref is None:
            ctx_ok = ctx_shown is None
        else:
            ctx_ok = ctx_shown is not None and abs(ctx_shown - ctx_ref) <= TOL + 1e-9
        if ctx_ok and ctx_text:
            # 整段相等：从行2 取出 ctx 这一个记号（数值 + 可选斜杠窗口），
            # 必须与期望文本完全相同（能分辨 22.00% 与 22.00%/1M）。
            if ctx_token(ctx_line) != ctx_text:
                ctx_ok = False
        if not ctx_ok:
            ok = False
            note = (note + " ctx:shown=%s ref=%s text=%r" % (
                ctx_shown, ctx_ref, ctx_text)).strip()
    return {"case": c["name"], "host": c["host"], "shown": shown,
            "ref": ref, "ctx_shown": ctx_shown, "ctx_ref": ctx_ref,
            "ok": ok, "note": note}


# ---------------------------------------------------------------- live

def newest(pattern, n=3):
    fs = [f for f in glob.glob(os.path.expanduser(pattern)) if os.path.isfile(f)]
    fs.sort(key=os.path.getmtime, reverse=True)
    return fs[:n]


def newest_stable(pattern, n=3, min_age_s=60):
    """最近修改但已稳定（至少 min_age_s 秒没有写入）的会话文件。
    活跃会话在读取和渲染之间会有新条目落盘，导致对拍器误报。"""
    import time
    fs = [f for f in glob.glob(os.path.expanduser(pattern)) if os.path.isfile(f)]
    now = time.time()
    fs = [f for f in fs if now - os.path.getmtime(f) >= min_age_s]
    fs.sort(key=os.path.getmtime, reverse=True)
    return fs[:n]


def live_cc_qc_agy(host):
    if host == "cc":
        pat = "~/.claude/projects/*/*.jsonl"
    elif host == "qc":
        pat = "~/.qoder/projects/*/*.jsonl"
    else:
        pat = "~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl"
    rows = []
    for path in newest_stable(pat):
        if host == "cc":
            recs = []
            events = []
            for line in open(path, encoding="utf-8", errors="replace"):
                if '"assistant"' not in line and "compact_boundary" not in line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get("type") == "system" and d.get("subtype") == "compact_boundary":
                    post = (d.get("compactMetadata") or {}).get("postTokens")
                    events.append(("c", post if isinstance(post, int) else 0))
                    continue
                m = d.get("message")
                if d.get("type") != "assistant" or not isinstance(m, dict):
                    continue
                u = m.get("usage") or {}
                text = ""
                c = m.get("content")
                if isinstance(c, list) and c and isinstance(c[0], dict):
                    text = str(c[0].get("text") or "")
                recs.append({"input": u.get("input_tokens") or 0,
                             "output": u.get("output_tokens") or 0,
                             "cr": u.get("cache_read_input_tokens") or 0,
                             "cw": u.get("cache_creation_input_tokens") or 0,
                             "sidechain": d.get("isSidechain") is True,
                             "synthetic": m.get("model") == "<synthetic>"
                                          or text == "No response requested.",
                             "api_error": d.get("isApiErrorMessage") is True,
                             "unmetered": d.get("isUnmetered") is True})
                events.append(("a", 0))
        elif host == "qc":
            recs = []
            events = []
            for line in open(path, encoding="utf-8", errors="replace"):
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get("type") == "system" and d.get("subtype") == "compact_boundary":
                    post = (d.get("compactMetadata") or {}).get("postTokens")
                    events.append(("c", post if isinstance(post, int) else 0))
                    continue
                m = d.get("message") or {}
                if m.get("role") != "assistant":
                    continue
                u = m.get("usage") or {}
                recs.append({"input": u.get("input_tokens") or 0,
                             "output": u.get("output_tokens") or 0,
                             "cr": u.get("cache_read_input_tokens") or 0,
                             "cw": u.get("cache_creation_input_tokens") or 0})
                events.append(("a", 0))
        else:
            recs = []
            for line in open(path, encoding="utf-8", errors="replace"):
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get("type") != "PLANNER_RESPONSE":
                    continue
                recs.append({"input": d.get("input_tokens") or 0,
                             "output": d.get("output_tokens") or 0,
                             "cr": d.get("cache_read_tokens") or 0, "cw": 0})
        ref, has_ref = reference_for(host, recs)
        work = tempfile.mkdtemp(prefix="wren-ch-live-%s-" % host)
        payload = {"cwd": "/tmp", "model": {"display_name": "m"},
                   "transcript_path": path,
                   "context_window": {"context_window_size": 1000000}}
        stdout = run_py_host(host, payload, path, work)
        shown = displayed_ch(stdout)
        row = verdict({"name": os.path.basename(path)[:48], "host": host},
                      shown, ref, has_ref)
        if host in ("cc", "qc", "agy"):
            post_tokens = None
            if host in ("cc", "qc") and events and events[-1][0] == "c":
                post_tokens = events[-1][1]   # 压缩后还没有新请求：用 postTokens
            ctx_ref_v, _fb = ref_ctx(host, recs, {"context_window_size": 1000000}, post_tokens)
            payload_ctx = {"cwd": "/tmp", "model": {"display_name": "m"},
                           "transcript_path": path,
                           "context_window": {"context_window_size": 1000000}}
            out_ctx = run_py_host(host, payload_ctx, path, work)
            row_ctx = verdict({"name": os.path.basename(path)[:44] + " [ctx]",
                               "host": host}, displayed_ch(out_ctx), ref, has_ref,
                              displayed_ctx(out_ctx), ctx_ref_v,
                              line2_of(out_ctx), None, True)
            rows.append(row_ctx)
        if host == "agy":
            uuid = os.path.basename(os.path.dirname(os.path.dirname(
                os.path.dirname(path))))  # .../brain/<uuid>/.system_generated/logs/x
            broken = os.path.expanduser(
                "~/.gemini/antigravity/brain/%s/.system_generated/logs/transcript.jsonl" % uuid)
            p2 = dict(payload, transcript_path=broken)
            out2 = run_py_host("agy", p2, broken, work,
                               env_extra={"AGY_CONFIG_DIR":
                                          os.path.expanduser("~/.gemini/antigravity-cli")})
            row2 = verdict({"name": row["case"] + " [remap]", "host": host},
                           displayed_ch(out2), ref, has_ref)
            rows.append(row2)
        rows.append(row)
        shutil.rmtree(work, ignore_errors=True)
    return rows


def live_pi():
    rows = []
    for path in newest_stable("~/.pi/agent/sessions/*/*.jsonl"):
        rows_raw = []
        for line in open(path, encoding="utf-8", errors="replace"):
            try:
                rows_raw.append(json.loads(line))
            except Exception:
                pass
        by = {d.get("id"): d for d in rows_raw if isinstance(d, dict) and d.get("id")}
        cur = rows_raw[-1] if rows_raw else None
        chain, seen = [], set()
        while isinstance(cur, dict) and cur.get("id") and cur["id"] not in seen:
            seen.add(cur["id"])
            chain.append(cur)
            cur = by.get(cur.get("parentId"))
        chain.reverse()
        recs = []
        for e in chain:
            m = e.get("message")
            if e.get("type") != "message" or not isinstance(m, dict):
                continue
            if m.get("role") != "assistant":
                continue
            u = m.get("usage") or {}
            recs.append({"input": u.get("input") or 0,
                         "output": u.get("output") or 0,
                         "cr": u.get("cacheRead") or 0,
                         "cw": u.get("cacheWrite") or 0,
                         "stop_reason": m.get("stopReason")})
        ref, has_ref = reference_for("pi", recs)
        work = tempfile.mkdtemp(prefix="wren-ch-live-pi-")
        stdout = run_pi(chain, work)
        rows.append(verdict({"name": os.path.basename(path)[:48], "host": "pi"},
                            displayed_ch(stdout), ref, has_ref))
        shutil.rmtree(work, ignore_errors=True)
    return rows


# ---------------------------------------------------------------- codex host

CODEX_URI = "ui://wren-statusline/footer"
CODEX_STATE_KEY = "com.openai/codex-statusline-state"


def _cx_usage_ok(u):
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


def _cx_totals_ok(u):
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


def _cx_pos(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if not math.isfinite(v) or v <= 0:
        return None
    return v


def ref_codex_scan(lines):
    """Independent reference state built from rollout JSONL lines."""
    st = {"last": None, "cum": None, "session_cr": 0, "session_cw": 0,
          "compactions": 0, "post_tokens": None, "ttft_ms": None,
          "win_tc": None, "win_ts": None}
    for line in lines:
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if not isinstance(rec, dict):
            continue
        rtype = rec.get("type")
        payload = rec.get("payload")
        if rtype == "compacted":
            st["compactions"] += 1
            pt = None
            if isinstance(payload, dict):
                cand = payload.get("postTokens")
                if isinstance(cand, int) and not isinstance(cand, bool) and cand >= 0:
                    pt = cand
                else:
                    cm = payload.get("compactMetadata")
                    if isinstance(cm, dict) and isinstance(cm.get("postTokens"), int) \
                            and not isinstance(cm.get("postTokens"), bool):
                        pt = cm.get("postTokens")
            if pt is not None:
                st["post_tokens"] = pt
            continue
        if rtype == "token_usage_record" and isinstance(payload, dict):
            usage = payload.get("usage")
            tot_raw = payload.get("thread_token_usage")
            if not isinstance(tot_raw, dict):
                tot_raw = payload.get("turn_token_usage")
        elif rtype == "event_msg" and isinstance(payload, dict):
            ptype = payload.get("type")
            if ptype == "task_started":
                w = _cx_pos(payload.get("model_context_window"))
                if w is not None:
                    st["win_ts"] = w
                continue
            if ptype == "task_complete":
                ms = payload.get("time_to_first_token_ms")
                if isinstance(ms, (int, float)) and not isinstance(ms, bool) \
                        and math.isfinite(ms) and ms >= 0:
                    st["ttft_ms"] = int(ms)
                continue
            if ptype != "token_count":
                continue
            info = payload.get("info")
            if not isinstance(info, dict):
                continue
            w = _cx_pos(info.get("model_context_window"))
            if w is not None:
                st["win_tc"] = w
            usage = info.get("last_token_usage")
            tot_raw = info.get("total_token_usage")
        else:
            continue
        req = _cx_usage_ok(usage)
        if req is None:
            continue
        st["last"] = {"input": req["input_tokens"],
                      "cached": req["cached_input_tokens"],
                      "cw": req["cache_write_input_tokens"],
                      "output": req["output_tokens"]}
        tot = _cx_totals_ok(tot_raw)
        if tot is not None:
            st["cum"] = {"input": tot["input_tokens"],
                         "cached": tot["cached_input_tokens"],
                         "cw": tot["cache_write_input_tokens"],
                         "output": tot["output_tokens"]}
            st["session_cr"] = tot["cached_input_tokens"]
            st["session_cw"] = tot["cache_write_input_tokens"]
    return st


def ref_codex_ch(st):
    last = st["last"]
    if not isinstance(last, dict):
        return None, False
    gate = (st["session_cr"] + st["session_cw"]
            + last["cached"] + last["cw"]) > 0
    if not gate:
        return None, True
    if last["cached"] <= 0:
        return 0.0, True
    return clamp(q2(last["cached"] / float(last["input"]) * 100.0)), True


def ref_codex_ctx(st, snapshot_usage):
    snap_ctx = snapshot_usage.get("context") if isinstance(snapshot_usage, dict) else None
    snap_win = None
    if isinstance(snap_ctx, dict):
        snap_win = _cx_pos(snap_ctx.get("context_window_size"))
    window = None
    for w in (st.get("win_tc"), st.get("win_ts"), snap_win):
        if w is not None and w > 0:
            window = w
            break
    if not window:
        return None
    last = st.get("last")
    if isinstance(last, dict) and last.get("input", 0) > 0:
        return clamp(q2(last["input"] / float(window) * 100.0))
    pt = st.get("post_tokens")
    if isinstance(pt, int) and not isinstance(pt, bool) and pt > 0:
        return clamp(q2(pt / float(window) * 100.0))
    if isinstance(snap_ctx, dict):
        used = snap_ctx.get("used_tokens")
        if isinstance(used, (int, float)) and not isinstance(used, bool) \
                and math.isfinite(used):
            return clamp(q2(used / float(window) * 100.0))
        pct = snap_ctx.get("used_percentage")
        if isinstance(pct, (int, float)) and not isinstance(pct, bool) \
                and math.isfinite(pct):
            return clamp(q2(pct))
    return None


def _cx_wire(u):
    inp = int(u.get("input", 0))
    cached = int(u.get("cached", 0))
    cw = int(u.get("cw", 0))
    out = int(u.get("output", 0))
    return {"input_tokens": inp, "cached_input_tokens": cached,
            "cache_write_input_tokens": cw, "output_tokens": out,
            "reasoning_output_tokens": 0, "total_tokens": inp + out}


def build_codex_rollout(events, thread_id):
    lines = [json.dumps({
        "timestamp": "2026-01-01T00:00:00Z", "ordinal": 0,
        "type": "session_meta",
        "payload": {"id": thread_id, "session_id": thread_id,
                    "timestamp": "2026-01-01T00:00:00Z", "cwd": "/tmp"}})]
    ordinal = 1
    for ev in events:
        kind = ev.get("kind")
        if kind == "token_count":
            info = {"last_token_usage": _cx_wire(ev["usage"])}
            if ev.get("total") is not None:
                info["total_token_usage"] = _cx_wire(ev["total"])
            if ev.get("window") is not None:
                info["model_context_window"] = ev["window"]
            rec = {"timestamp": "2026-01-01T00:00:00Z", "ordinal": ordinal,
                   "type": "event_msg",
                   "payload": {"type": "token_count", "info": info}}
        elif kind == "token_usage_record":
            payload = {"usage": _cx_wire(ev["usage"])}
            if ev.get("thread_total") is not None:
                payload["thread_token_usage"] = _cx_wire(ev["thread_total"])
            if ev.get("turn_total") is not None:
                payload["turn_token_usage"] = _cx_wire(ev["turn_total"])
            rec = {"timestamp": "2026-01-01T00:00:00Z", "ordinal": ordinal,
                   "type": "token_usage_record", "payload": payload}
        elif kind == "task_started":
            rec = {"timestamp": "2026-01-01T00:00:00Z", "ordinal": ordinal,
                   "type": "event_msg",
                   "payload": {"type": "task_started",
                               "model_context_window": ev["window"]}}
        elif kind == "task_complete":
            rec = {"timestamp": "2026-01-01T00:00:00Z", "ordinal": ordinal,
                   "type": "event_msg",
                   "payload": {"type": "task_complete",
                               "time_to_first_token_ms": ev["ttft_ms"]}}
        elif kind == "compacted":
            payload = {"message": "summary"}
            if ev.get("post_tokens") is not None:
                payload["postTokens"] = ev["post_tokens"]
            rec = {"timestamp": "2026-01-01T00:00:00Z", "ordinal": ordinal,
                   "type": "compacted", "payload": payload}
        else:
            continue
        lines.append(json.dumps(rec, ensure_ascii=False))
        ordinal += 1
    return lines


def codex_fixtures():
    def c(name, events, snapshot_usage=None, ctx_check=False):
        return {"name": name, "host": "codex", "events": events,
                "snapshot_usage": snapshot_usage or {},
                "ctx_check": ctx_check}
    W = lambda i, cached=0, cw=0, o=10: {"input": i, "cached": cached, "cw": cw, "output": o}
    return [
        c("codex-regular", [
            {"kind": "token_count", "usage": W(1000, 500), "total": W(1000, 500)},
            {"kind": "token_count", "usage": W(2000, 1800, o=20),
             "total": W(3000, 2300, o=30)}]),
        c("codex-cr0-show", [
            {"kind": "token_count", "usage": W(1000, 900), "total": W(1000, 900)},
            {"kind": "token_count", "usage": W(500, 0, o=5),
             "total": W(1500, 900, o=15)}]),
        c("codex-no-cache-hidden", [
            {"kind": "token_count", "usage": W(1000, 0), "total": W(1000, 0)}]),
        c("codex-invalid-skip", [
            {"kind": "token_count", "usage": W(1000, 900), "total": W(1000, 900)},
            {"kind": "token_count", "usage": W(0, 0, o=0), "total": W(1000, 900)},
            {"kind": "token_usage_record", "usage": W(100, 200, o=5),
             "thread_total": W(1100, 1100, o=15)}]),
        c("codex-both-records", [
            {"kind": "token_count", "usage": W(1000, 400), "total": W(1000, 400)},
            {"kind": "token_usage_record", "usage": W(1000, 400),
             "thread_total": W(1000, 400)}]),
        c("ctx-codex-request", [
            {"kind": "token_count", "usage": W(50000, 10000),
             "total": W(50000, 10000), "window": 200000}],
          snapshot_usage={"context": {"used_tokens": 90000,
                                      "context_window_size": 1000000}},
          ctx_check=True),
        c("ctx-codex-task-window", [
            {"kind": "task_started", "window": 200000},
            {"kind": "token_count", "usage": W(50000, 0),
             "total": W(50000, 0)}],
          snapshot_usage={"context": {"context_window_size": 1000000}},
          ctx_check=True),
        c("ctx-codex-post-tokens", [
            {"kind": "task_started", "window": 1000000},
            {"kind": "compacted", "post_tokens": 284200}],
          ctx_check=True),
        c("ctx-codex-snapshot-used", [],
          snapshot_usage={"context": {"used_tokens": 50000,
                                      "context_window_size": 200000}},
          ctx_check=True),
        c("ctx-codex-used-pct", [],
          snapshot_usage={"context": {"used_percentage": 23.5,
                                      "context_window_size": 1000000}},
          ctx_check=True),
        c("ctx-codex-no-window", [
            {"kind": "token_count", "usage": W(50000, 0),
             "total": W(50000, 0)}],
          ctx_check=True),
    ]


def flatten_ui_text(tree):
    lines = []
    for row in tree.get("children", []):
        parts = []
        for child in row.get("children", []):
            if isinstance(child, dict) and child.get("type") == "text":
                parts.append("".join(str(x) for x in child.get("children", [])))
        lines.append(" ".join(parts))
    return lines


class CodexGuard(object):
    """Process guardrail for codex MCP children: start_new_session, timeout
    killpg, stdin closed in finally, ps evidence for residual/zombies."""

    def __init__(self, workroot):
        self.workroot = workroot
        self.children = 0
        self.pgids = set()
        self.errors = []
        rows = self._ps()
        me = os.getpid()
        self.baseline_z = {r["pid"] for r in rows
                           if r["stat"].startswith("Z")}

    @staticmethod
    def _ps():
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

    @staticmethod
    def _pgid_rows():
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

    def run_request(self, payload, codex_home, case_name):
        self.children += 1
        wd = os.path.join(self.workroot,
                          re.sub(r"[^A-Za-z0-9_.-]", "_", case_name))
        os.makedirs(wd, exist_ok=True)
        marker = os.path.join(wd, "run-%d-wren-codex.py" % self.children)
        shutil.copy2(os.path.join(WREN, "wren-codex.py"), marker)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("WREN_") and not k.startswith("HERDR_")
               and k != "XDG_CONFIG_HOME"}
        env.update({"CODEX_HOME": codex_home, "HOME": os.path.join(wd, "home"),
                    "PYTHONDONTWRITEBYTECODE": "1"})
        os.makedirs(env["HOME"], exist_ok=True)
        init = json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                           "params": {"protocolVersion": "2025-06-18",
                                      "capabilities": {},
                                      "clientInfo": {"name": "verify",
                                                     "version": "1"}}})
        req = json.dumps({"jsonrpc": "2.0", "id": 1,
                          "method": "resources/read",
                          "params": {"uri": CODEX_URI,
                                     "_meta": {CODEX_STATE_KEY: payload}}})
        data = (init + "\n" + req + "\n").encode("utf-8")
        proc = subprocess.Popen([sys.executable, marker], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=env, start_new_session=True)
        self.pgids.add(proc.pid)
        timed_out = False
        out = b""
        err = b""
        try:
            out, err = proc.communicate(input=data, timeout=5)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except Exception:
                    pass
            try:
                out, err = proc.communicate(timeout=3)
            except Exception:
                out, err = b"", b""
        finally:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except Exception:
                pass
        if timed_out or proc.returncode != 0 or err:
            self.errors.append("%s rc=%r timed_out=%s stderr=%r"
                               % (case_name, proc.returncode, timed_out,
                                  err[:100]))
        time.sleep(0.05)
        rows = self._ps()
        marker_rows = [r for r in rows if marker in r["args"]
                       and "ps -axww" not in r["args"]]
        new_z = [r["pid"] for r in rows
                 if r["stat"].startswith("Z")
                 and r["pid"] not in self.baseline_z
                 and r["ppid"] in (1, os.getpid())]
        if marker_rows:
            for r in marker_rows:
                try:
                    os.kill(r["pid"], signal.SIGKILL)
                except Exception:
                    pass
            self.errors.append("%s residual child=%s"
                               % (case_name, [r["pid"] for r in marker_rows]))
        pgid_rows = [r for r in self._pgid_rows()
                     if r["pgid"] == proc.pid and r["pid"] != os.getpid()]
        if pgid_rows:
            for r in pgid_rows:
                try:
                    os.kill(r["pid"], signal.SIGKILL)
                except Exception:
                    pass
            self.errors.append("%s residual pgid=%s"
                               % (case_name, [(r["pid"], r["pgid"], r["stat"])
                                              for r in pgid_rows]))
        if new_z:
            self.errors.append("%s new zombies=%s" % (case_name, new_z))
        reply = None
        for line in out.decode("utf-8", "replace").splitlines():
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if obj.get("id") == 1:
                reply = obj
        return reply

    def evidence(self):
        rows = self._ps()
        marker_rows = [r for r in rows if self.workroot in r["args"]
                       and "ps -axww" not in r["args"]]
        new_z = [r["pid"] for r in rows
                 if r["stat"].startswith("Z")
                 and r["pid"] not in self.baseline_z
                 and r["ppid"] in (1, os.getpid())]
        me = os.getpid()
        pgid_rows = [r for r in self._pgid_rows()
                     if r["pgid"] in self.pgids and r["pid"] != me]
        pgid_z = [r["pid"] for r in pgid_rows if r["stat"].startswith("Z")]
        ok = not marker_rows and not new_z and not pgid_rows
        print("codex guardrail: residual child processes=%d; "
              "pgid processes=%d (groups=%d, pgid zombies=%d); "
              "new zombies=%d (children=%d)"
              % (len(marker_rows), len(pgid_rows), len(self.pgids),
                 len(pgid_z), len(new_z), self.children))
        if pgid_rows:
            print("codex guardrail detail: pgid residual=%s"
                  % [(r["pid"], r["pgid"], r["stat"]) for r in pgid_rows])
        return ok


def run_codex_case(c, workdir, guard):
    tid = "00000000-0000-4000-8000-%012d" % (abs(hash(c["name"])) % 10**12)
    ch = os.path.join(workdir, "codex-home")
    lines = build_codex_rollout(c["events"], tid)
    rpath = os.path.join(ch, "sessions", "2026", "01", "01",
                         "rollout-2026-01-01T00-00-00-%s.jsonl" % tid)
    os.makedirs(os.path.dirname(rpath), exist_ok=True)
    with open(rpath, "w", encoding="utf-8") as fh:
        for ln in lines:
            fh.write(ln + "\n")
    st = ref_codex_scan(lines)
    ref, has_ref = ref_codex_ch(st)
    snap_usage = c.get("snapshot_usage") or {}
    snap = {"thread": {"id": tid, "workspace": {"cwd": "/nonexistent-wren-codex"},
                       "model": {"display_name": "m"}}}
    if snap_usage:
        snap["thread"]["usage"] = snap_usage
    reply = guard.run_request(snap, ch, c["name"])
    shown = None
    ctx_shown = None
    line2 = ""
    ctx_text = None
    ctx_ref = None
    if reply and "result" in reply:
        text = reply["result"]["contents"][0]["text"]
        tree = json.loads(text)
        ulines = flatten_ui_text(tree)
        line2 = ulines[1] if len(ulines) > 1 else ""
        shown = displayed_ch("\n" + line2)
        if c.get("ctx_check"):
            ctx_shown = displayed_ctx("\n" + line2)
            ctx_ref = ref_codex_ctx(st, snap_usage)
            if ctx_ref is not None:
                w = None
                for cand in (st.get("win_tc"), st.get("win_ts"),
                             (snap_usage.get("context") or {}).get("context_window_size")):
                    cand_p = _cx_pos(cand)
                    if cand_p:
                        w = cand_p
                        break
                ctx_text = "%.2f%%/%s" % (ctx_ref, fmt_win(w))
    elif reply is None:
        guard.errors.append("%s: no resources/read reply" % c["name"])
    return verdict(c, shown, ref, has_ref, ctx_shown, ctx_ref,
                   line2, ctx_text, c.get("ctx_check", False))


def live_codex(guard):
    codex_home = os.environ.get("CODEX_HOME") or os.path.join(
        os.path.expanduser("~"), ".codex")
    root = os.path.join(codex_home, "sessions")
    files = []
    if os.path.isdir(root):
        for dirpath, _dirs, fnames in os.walk(root):
            for fn in fnames:
                if fn.startswith("rollout-") and fn.endswith(".jsonl"):
                    p = os.path.join(dirpath, fn)
                    try:
                        files.append((os.path.getmtime(p), p))
                    except OSError:
                        pass
        files.sort(reverse=True)
    rows = []
    if not files:
        print("codex: SKIP (no local codex sessions)")
        return rows
    for _mt, path in files[:2]:
        base = os.path.basename(path)
        stem = base[len("rollout-"):-len(".jsonl")] if base.startswith("rollout-") else base
        tid = "-".join(stem.split("-")[-5:])
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lines = [ln.rstrip("\n") for ln in fh if ln.strip()]
        except OSError:
            continue
        st = ref_codex_scan(lines)
        ref, has_ref = ref_codex_ch(st)
        snap = {"thread": {"id": tid, "workspace": {"cwd": "/nonexistent-wren-codex"},
                           "model": {"display_name": "m"}}}
        reply = guard.run_request(snap, codex_home, "live-" + stem[:32])
        if not reply or "result" not in reply:
            rows.append(verdict({"name": base[:44], "host": "codex"},
                                None, ref, has_ref))
            continue
        tree = json.loads(reply["result"]["contents"][0]["text"])
        ulines = flatten_ui_text(tree)
        line2 = ulines[1] if len(ulines) > 1 else ""
        rows.append(verdict({"name": base[:44], "host": "codex"},
                            displayed_ch("\n" + line2), ref, has_ref))
        st2 = ref_codex_scan(lines)
        ctx_ref = ref_codex_ctx(st2, {})
        ctx_text = None
        if ctx_ref is not None:
            w = None
            for cand in (st2.get("win_tc"), st2.get("win_ts")):
                cand_p = _cx_pos(cand)
                if cand_p:
                    w = cand_p
                    break
            if w:
                ctx_text = "%.2f%%/%s" % (ctx_ref, fmt_win(w))
        rows.append(verdict({"name": base[:40] + " [ctx]", "host": "codex"},
                            displayed_ch("\n" + line2), ref, has_ref,
                            displayed_ctx("\n" + line2), ctx_ref,
                            line2, ctx_text, True))
    return rows


# ---------------------------------------------------------------- main

def print_rows(rows):
    print("%-6s %-44s %-9s %-9s %-9s %-9s %s" % (
        "host", "case", "CH", "CH_ref", "ctx", "ctx_ref", "result"))
    for r in rows:
        shown = "-" if r["shown"] is None else "%.2f" % r["shown"]
        ref = "-" if r["ref"] is None else "%.2f" % r["ref"]
        cs = r.get("ctx_shown")
        cr = r.get("ctx_ref")
        ctx = "-" if cs is None else "%.2f" % cs
        ctxr = "-" if cr is None else "%.2f" % cr
        print("%-6s %-44s %-9s %-9s %-9s %-9s %s %s" % (
            r["host"], r["case"], shown, ref, ctx, ctxr,
            "PASS" if r["ok"] else "FAIL", r["note"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixtures", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--case", default="")
    ap.add_argument("--host", default="")
    args = ap.parse_args()
    if not args.fixtures and not args.live:
        ap.error("choose --fixtures or --live")
    rows = []
    codex_guard = None
    if args.fixtures:
        pii = pii_findings()
        if pii:
            print("PII in fixtures:")
            for h in pii:
                print("  " + h)
            return 2
        work = tempfile.mkdtemp(prefix="wren-ch-fix-")
        try:
            if args.host == "codex":
                codex_guard = CodexGuard(work)
                for c in codex_fixtures():
                    if args.case and args.case not in c["name"]:
                        continue
                    rows.append(run_codex_case(c, work, codex_guard))
            else:
                for c in fixtures():
                    if args.case and args.case not in c["name"]:
                        continue
                    rows.append(run_case(c, work))
        finally:
            pass
        if args.host == "codex":
            codex_ok = codex_guard.evidence()
            if not codex_ok or codex_guard.errors:
                for e in codex_guard.errors:
                    print("codex guardrail error: " + e)
                shutil.rmtree(work, ignore_errors=True)
                return 1
        shutil.rmtree(work, ignore_errors=True)
    if args.live:
        if args.host == "codex":
            work = tempfile.mkdtemp(prefix="wren-ch-live-codex-")
            codex_guard = CodexGuard(work)
            rows.extend(live_codex(codex_guard))
            codex_ok = codex_guard.evidence()
            if not codex_ok or codex_guard.errors:
                for e in codex_guard.errors:
                    print("codex guardrail error: " + e)
                shutil.rmtree(work, ignore_errors=True)
                return 1
            shutil.rmtree(work, ignore_errors=True)
        else:
            for host in ("cc", "qc", "agy"):
                rows.extend(live_cc_qc_agy(host))
            rows.extend(live_pi())
            print("oc: SKIP (no local opencode sessions)")
    print_rows(rows)
    fails = [r for r in rows if not r["ok"]]
    print("\n%d case(s), %d failed" % (len(rows), len(fails)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
