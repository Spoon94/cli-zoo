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
import os
import re
import shutil
import subprocess
import sys
import tempfile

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
    for _ in range(15):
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
  getContextUsage: () => ({ tokens: 1000, contextWindow: 1000000, percent: 0.5 }), ui };
await handlers.find((h) => h[0] === "session_start")[1]({}, ctx);
const theme = { fg: (_c, s) => s, getColorMode: () => "none" };
const footer = footerFactory({ requestRender: () => {} }, theme,
  { getGitBranch: () => null, onBranchChange: () => () => {} });
process.stdout.write(footer.render(Number(process.env.WIDTH || 200)).join("\\n"));
process.exit(0);
''')
    return d


def run_pi(branch, workdir):
    d = ensure_pi_harness(workdir)
    bf = os.path.join(d, "branch.json")
    with open(bf, "w", encoding="utf-8") as fh:
        json.dump(branch, fh, ensure_ascii=False)
    env = {k: v for k, v in os.environ.items()
           if k not in ("COLUMNS", "NO_COLOR")}
    env.update({"NO_COLOR": "1", "WIDTH": "200", "BRANCH_FILE": bf,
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


def oc_input_from(records, last):
    inp = sum(max(0, r.get("input", 0)) for r in records)
    out = sum(max(0, r.get("output", 0)) for r in records)
    cr = sum(max(0, r.get("cr", 0)) for r in records)
    cw = sum(max(0, r.get("cw", 0)) for r in records)
    data = {
        "width": 200, "cwd": "/tmp", "home": "/home/u", "branch": None,
        "head": "", "ab": "", "added": 0, "modified": 0, "deleted": 0,
        "herdr": "", "durationMs": None,
        "inputTokens": inp, "outputTokens": out, "cacheRead": cr,
        "cacheWrite": cw, "compactions": 0, "ctxPercent": None,
        "ctxWindow": 1000000, "model": "m", "thinking": "",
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
    if host == "pi":
        stdout = run_pi(build_pi(records), workdir)
        shown = displayed_ch(stdout)
    elif host == "oc":
        last = c.get("oc_last") or select_oc(records)
        stdout = run_oc(oc_input_from(records, last), workdir)
        shown = displayed_ch(stdout)
    else:
        transcript = os.path.join(workdir, "transcript-%s.jsonl" % host)
        write_lines(transcript, {"cc": build_cc, "qc": build_qc,
                                 "agy": build_agy}[host](records))
        payload = {"cwd": "/tmp", "model": {"display_name": "m"},
                   "transcript_path": transcript,
                   "context_window": {"context_window_size": 1000000}}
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
        elif c.get("stale_cache"):
            write_stale_cache(host, transcript, cache, records)
        stdout = run_py_host(host, payload, transcript, workdir)
        shown = displayed_ch(stdout)
    return verdict(c, shown, ref, has_ref)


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
             "turn_first_ts": None}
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


def verdict(c, shown, ref, has_ref):
    if ref is None and has_ref is False:
        ok = shown is None
        note = "no valid request -> hidden"
    elif ref is None:
        ok = shown is None
        note = "reference hidden"
    else:
        ok = shown is not None and abs(shown - ref) <= TOL
        note = ""
    return {"case": c["name"], "host": c["host"], "shown": shown,
            "ref": ref, "ok": ok, "note": note}


# ---------------------------------------------------------------- live

def newest(pattern, n=3):
    fs = [f for f in glob.glob(os.path.expanduser(pattern)) if os.path.isfile(f)]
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
    for path in newest(pat):
        if host == "cc":
            recs = []
            for line in open(path, encoding="utf-8", errors="replace"):
                if '"assistant"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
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
        elif host == "qc":
            recs = []
            for line in open(path, encoding="utf-8", errors="replace"):
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                m = d.get("message") or {}
                if m.get("role") != "assistant":
                    continue
                u = m.get("usage") or {}
                recs.append({"input": u.get("input_tokens") or 0,
                             "output": u.get("output_tokens") or 0,
                             "cr": u.get("cache_read_input_tokens") or 0,
                             "cw": u.get("cache_creation_input_tokens") or 0})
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
    for path in newest("~/.pi/agent/sessions/*/*.jsonl"):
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


# ---------------------------------------------------------------- main

def print_rows(rows):
    print("%-6s %-48s %-10s %-10s %s" % ("host", "case", "displayed", "reference", "result"))
    for r in rows:
        shown = "-" if r["shown"] is None else "%.2f" % r["shown"]
        ref = "-" if r["ref"] is None else "%.2f" % r["ref"]
        print("%-6s %-48s %-10s %-10s %s %s" % (
            r["host"], r["case"], shown, ref,
            "PASS" if r["ok"] else "FAIL", r["note"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixtures", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--case", default="")
    args = ap.parse_args()
    if not args.fixtures and not args.live:
        ap.error("choose --fixtures or --live")
    rows = []
    if args.fixtures:
        pii = pii_findings()
        if pii:
            print("PII in fixtures:")
            for h in pii:
                print("  " + h)
            return 2
        work = tempfile.mkdtemp(prefix="wren-ch-fix-")
        try:
            for c in fixtures():
                if args.case and args.case not in c["name"]:
                    continue
                rows.append(run_case(c, work))
        finally:
            shutil.rmtree(work, ignore_errors=True)
    if args.live:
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
