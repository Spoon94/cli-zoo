#!/usr/bin/env python3
"""wren performance/resource bench for the transcript-reading hosts (AC10).

Scope: cc, qc and agy read transcript files. pi/oc are in-process plugins with
no cold/warm scan path and are exempt.

For each host the bench writes one synthetic transcript (default 50 MiB, no
real session data) and measures three runs, each in a fresh worker process so
CPU time and peak RSS belong to that single payload invocation:

  cold   empty cache directory
  hot    same transcript, cache already at EOF, file unchanged
  incr   append 1 MiB of valid records, then run again

Two extra groups: resumable (cc/qc, 100 MiB, every frame externally cancelled
with SIGTERM after 1s; offsets must advance to EOF) and giant-line (cc/qc, a
50 MiB single line between normal lines must be skipped without blowing RSS).

agy additionally caps a scan at SCAN_BUDGET_S=1.0, so its cold/incr runs loop
until the cache offset reaches the file size, accumulating CPU and taking the
largest per-frame RSS. A second agy group sets WREN_AGY_SCAN_BUDGET=5.0 as a
control.

Pass criteria (exit non-zero on failure):
  - every run: rc 0, exactly two stdout lines, empty stderr
  - hot CPU  <= 20% of cold CPU
  - incr CPU <= 20% of cold CPU
  - peak RSS <= 40 MiB for every measured run (absolute bound)
  - no new zombie orphaned to init after any run (pre-existing host zombies
    are recorded and excluded), no tagged child left behind

It also independently checks git process-tree cleanup: a fake git forks a
tagged grandchild; wren must reap the whole tree after a git timeout and after
SIGTERM / SIGHUP / SIGINT. The two-line check is applied to normal runs and the
git-timeout path; cc/qc are allowed to exit silently on signals because the
host is closing the pane and T203 only requires rc 0 plus no orphans there.

Usage: python3 .test_scripts/wren-perf-bench.py [--size-mb 50] [--keep]
"""
import argparse
import hashlib
import json
import os
import random
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid

WREN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "zoo-scripts", "wren")
SCRIPTS = {"cc": "wren-cc.py", "qc": "wren-qc.py", "agy": "wren-agy.py"}
HOSTS = ("cc", "qc", "agy")


def rss_bytes(value):
    """ru_maxrss: bytes on macOS, KiB on Linux."""
    return int(value) if sys.platform == "darwin" else int(value) * 1024


def ps_table():
    r = subprocess.run(["ps", "-axww", "-o", "stat=,pid=,ppid=,args="],
                       capture_output=True, text=True)
    rows = []
    for line in r.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4:
            rows.append({"stat": parts[0], "pid": int(parts[1]),
                         "ppid": int(parts[2]), "args": parts[3]})
    return rows


def zombie_pids():
    return {row["pid"] for row in ps_table() if row["stat"].startswith("Z")}


def zombie_rows():
    return [row for row in ps_table() if row["stat"].startswith("Z")]


def orphan_zombies(base):
    """New zombies reparented to init. Pre-existing/unrelated zombies (the host
    has some) are excluded; a wren child orphaned by our run lands on ppid 1."""
    return [row for row in zombie_rows()
            if row["pid"] not in base and row["ppid"] == 1]


def tagged_pids(tag):
    return [row for row in ps_table() if tag in row["args"]
            and "ps -axww" not in row["args"]]


def wait_gone(tag, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not tagged_pids(tag):
            return True
        time.sleep(0.05)
    return False


def kill_tagged(tag):
    for row in tagged_pids(tag):
        try:
            os.kill(row["pid"], signal.SIGKILL)
        except OSError:
            pass


# --------------------------------------------------------------------------
# synthetic transcripts
# --------------------------------------------------------------------------

def _cc_line(rid, rng):
    line = {"type": "assistant", "timestamp": "2026-01-01T00:00:00Z",
            "message": {"id": "msg_%d" % rid, "model": "m",
                        "role": "assistant",
                        "content": [{"type": "text", "text": "x"}],
                        "usage": {"input_tokens": rng.randrange(100, 4000),
                                  "output_tokens": rng.randrange(1, 200),
                                  "cache_read_input_tokens": rng.randrange(0, 4000),
                                  "cache_creation_input_tokens": 0}}}
    return json.dumps(line) + "\n"


def _qc_line(i, rng):
    line = {"type": "assistant", "timestamp": "2026-01-01T00:00:00Z",
            "message": {"role": "assistant",
                        "usage": {"input_tokens": rng.randrange(100, 4000),
                                  "output_tokens": rng.randrange(1, 200),
                                  "cache_read_input_tokens": rng.randrange(0, 4000),
                                  "cache_creation_input_tokens": 0,
                                  "context_usage_ratio": 0.001}}}
    return json.dumps(line) + "\n"


def _agy_lines(i, rng):
    out = []
    if i % 20 == 0:
        out.append(json.dumps({"step_index": i, "source": "USER_EXPLICIT",
                               "type": "USER_INPUT", "status": "DONE",
                               "created_at": "2026-01-01T00:00:00Z",
                               "content": "hi"}) + "\n")
    out.append(json.dumps({"step_index": i + 1, "source": "MODEL",
                           "type": "PLANNER_RESPONSE", "status": "DONE",
                           "created_at": "2026-01-01T00:00:01Z", "model": "m",
                           "input_tokens": rng.randrange(100, 4000),
                           "output_tokens": rng.randrange(1, 200),
                           "cache_read_tokens": rng.randrange(0, 4000),
                           "content": "x"}) + "\n")
    return out


def gen_records(host, count, start=0, seed=7):
    """Yield `count` logical records; cc repeats each message 2-4 times."""
    rng = random.Random(seed + start)
    for i in range(start, start + count):
        if host == "cc":
            for _ in range(rng.randrange(2, 5)):
                yield _cc_line(i, rng)
        elif host == "qc":
            yield _qc_line(i, rng)
        else:
            for line in _agy_lines(i, rng):
                yield line


def write_transcript(path, host, size_bytes):
    written = 0
    i = 0
    with open(path, "w", encoding="utf-8") as fh:
        while written < size_bytes:
            for line in gen_records(host, 256, start=i):
                fh.write(line)
                written += len(line.encode("utf-8"))
            i += 256
    return os.path.getsize(path)


def append_transcript(path, host, size_bytes):
    with open(path, "a", encoding="utf-8") as fh:
        written = 0
        i = 10_000_000
        while written < size_bytes:
            for line in gen_records(host, 256, start=i):
                fh.write(line)
                written += len(line.encode("utf-8"))
            i += 256
    return os.path.getsize(path)


# --------------------------------------------------------------------------
# single payload run (worker) and cache inspection
# --------------------------------------------------------------------------

def cache_file(cache_dir, host, transcript):
    h = hashlib.sha1(str(transcript).encode()).hexdigest()[:16]
    return os.path.join(cache_dir, "%s-%s.json" % (host, h))


def cache_offset(cache_dir, host, transcript):
    try:
        with open(cache_file(cache_dir, host, transcript), encoding="utf-8") as fh:
            d = json.load(fh)
        return int(d.get("offset") or 0)
    except (OSError, ValueError, TypeError):
        return 0


def worker_main(argv):
    """Run one payload and report that child's rusage only."""
    host, transcript, cache_dir, cwd, extra = argv
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("WREN_")}
    env.update({"NO_COLOR": "1", "COLUMNS": "120", "WREN_CACHE_DIR": cache_dir})
    env.update(json.loads(extra or "{}"))
    payload = {"cwd": cwd, "workspace": {"current_dir": cwd},
               "model": {"display_name": "m"},
               "transcript_path": transcript,
               "context_window": {"context_window_size": 1000000}}
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, os.path.join(WREN, SCRIPTS[host])],
                       input=json.dumps(payload).encode(),
                       capture_output=True, env=env, timeout=120)
    wall = time.monotonic() - t0
    ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    text = r.stdout.decode("utf-8", "replace")
    lines = text.splitlines()
    out = {"rc": r.returncode,
           "lines": len(lines),
           "line2": lines[-1] if len(lines) == 2 else "",
           "stderr": len(r.stderr),
           "cpu": ru.ru_utime + ru.ru_stime,
           "maxrss": rss_bytes(ru.ru_maxrss),
           "wall": wall,
           "offset": cache_offset(cache_dir, host, transcript)}
    print(json.dumps(out))


def cancel_worker_main(argv):
    """Run one payload, then send SIGTERM after `delay` seconds (host cancel)."""
    host, transcript, cache_dir, cwd, extra, delay = argv
    env = {k: v for k, v in os.environ.items() if not k.startswith("WREN_")}
    env.update({"NO_COLOR": "1", "COLUMNS": "120", "WREN_CACHE_DIR": cache_dir})
    env.update(json.loads(extra or "{}"))
    payload = {"cwd": cwd, "workspace": {"current_dir": cwd},
               "model": {"display_name": "m"},
               "transcript_path": transcript,
               "context_window": {"context_window_size": 1000000}}
    p = subprocess.Popen([sys.executable, os.path.join(WREN, SCRIPTS[host])],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=env,
                         start_new_session=True)
    p.stdin.write(json.dumps(payload).encode())
    p.stdin.close()
    time.sleep(float(delay))
    if p.poll() is None:
        try:
            os.kill(p.pid, signal.SIGTERM)
        except OSError:
            pass
    out, err = p.communicate(timeout=60)
    ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    text = out.decode("utf-8", "replace")
    lines = text.splitlines()
    print(json.dumps({"rc": p.returncode, "lines": len(lines),
                      "line2": lines[-1] if len(lines) == 2 else "",
                      "stderr": len(err),
                      "cpu": ru.ru_utime + ru.ru_stime,
                      "maxrss": rss_bytes(ru.ru_maxrss), "wall": 0.0,
                      "offset": cache_offset(cache_dir, host, transcript)}))


def measure_cancel(host, transcript, cache_dir, cwd, extra_env, tag, delay=1.0):
    spec = json.dumps(extra_env or {})
    r = subprocess.run([sys.executable, os.path.abspath(__file__),
                        "--cancel-worker", host, transcript, cache_dir, cwd,
                        spec, str(delay)],
                       capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError("cancel worker failed for %s: %s"
                           % (host, r.stderr[-400:]))
    res = json.loads(r.stdout.strip().splitlines()[-1])
    res["zombies"] = zombie_pids()
    res["leftover"] = tagged_pids(tag) if tag else []
    return res


def measure(host, transcript, cache_dir, cwd, extra_env=None, tag=""):
    spec = json.dumps(extra_env or {})
    r = subprocess.run([sys.executable, os.path.abspath(__file__), "--worker",
                        host, transcript, cache_dir, cwd, spec],
                       capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError("worker failed for %s: %s" % (host, r.stderr[-400:]))
    res = json.loads(r.stdout.strip().splitlines()[-1])
    res["zombies"] = zombie_pids()
    res["leftover"] = tagged_pids(tag) if tag else []
    return res


def run_until_eof(host, transcript, cache_dir, cwd, extra_env, tag, max_frames=200):
    """Loop until the cache offset reaches the file size (agy scan budget)."""
    frames = []
    size = os.path.getsize(transcript)
    for _ in range(max_frames):
        res = measure(host, transcript, cache_dir, cwd, extra_env, tag)
        frames.append(res)
        if res["offset"] >= size:
            return frames
        if len(frames) > 2 and res["offset"] <= frames[-2]["offset"]:
            return frames  # no progress: caller reports failure
    return frames


# --------------------------------------------------------------------------
# git tree cleanup check
# --------------------------------------------------------------------------

def fake_git(root, tag):
    d = os.path.join(root, "fakebin-" + tag)
    os.makedirs(d, exist_ok=True)
    git = os.path.join(d, "git")
    with open(git, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\n"
                 "python3 -c 'import time; time.sleep(60)' '%s' &\n"
                 "sleep 60\n" % tag)
    os.chmod(git, 0o755)
    return d


def payload_env(root, bindir, tag):
    env = {k: v for k, v in os.environ.items() if not k.startswith("WREN_")}
    env.update({"NO_COLOR": "1", "COLUMNS": "120",
                "PATH": bindir + ":" + os.environ.get("PATH", ""),
                "WREN_CACHE_DIR": os.path.join(root, "git-cache-" + tag)})
    return env


def run_git_case(host, root, tag, sig=None, timeout=15):
    bindir = fake_git(root, tag)
    cwd = os.path.join(root, "nogit")
    os.makedirs(cwd, exist_ok=True)
    payload = json.dumps({"cwd": cwd, "model": {"display_name": "m"}}).encode()
    p = subprocess.Popen([sys.executable, os.path.join(WREN, SCRIPTS[host])],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=payload_env(root, bindir, tag),
                         start_new_session=True)
    p.stdin.write(payload)
    p.stdin.close()
    deadline = time.time() + 5
    while time.time() < deadline and not tagged_pids(tag) and p.poll() is None:
        time.sleep(0.02)
    seen = [row["pid"] for row in tagged_pids(tag)]
    if sig is not None:
        os.kill(p.pid, sig)
    try:
        out, err = p.communicate(timeout=timeout)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        p.kill()
        out, err = p.communicate()
        rc = -9
    gone = wait_gone(tag, 2.0)
    if not gone:
        kill_tagged(tag)
    time.sleep(0.3)
    zrows = {row["pid"]: row for row in zombie_rows()}
    zombie = [pid for pid in seen if pid in zrows]
    lines = len(out.decode("utf-8", "replace").splitlines())
    return {"rc": rc, "lines": lines, "stderr": len(err), "gone": gone,
            "zombie": zombie}


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size-mb", type=int, default=50)
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--worker", nargs=5, help=argparse.SUPPRESS)
    ap.add_argument("--cancel-worker", nargs=6, help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.worker:
        worker_main(args.worker)
        return 0
    if args.cancel_worker:
        cancel_worker_main(args.cancel_worker)
        return 0

    root = tempfile.mkdtemp(prefix="wren-perf-")
    tag = "wrnpb%d%s" % (os.getpid(), uuid.uuid4().hex[:8])
    size_bytes = args.size_mb * 1024 * 1024
    failures = []
    base_zombies = zombie_pids()
    rows = []
    transcripts = {}

    def check_run(label, res):
        if res["rc"] != 0:
            failures.append("%s rc=%s" % (label, res["rc"]))
        if res["lines"] != 2:
            failures.append("%s lines=%s" % (label, res["lines"]))
        if res["stderr"]:
            failures.append("%s stderr=%d" % (label, res["stderr"]))
        if res["maxrss"] > 40 * 1024 * 1024:
            failures.append("%s RSS %.1f MiB > 40 MiB"
                            % (label, res["maxrss"] / (1024.0 * 1024.0)))
        time.sleep(0.2)
        new_z = orphan_zombies(base_zombies)
        if new_z:
            failures.append("%s new orphan zombies=%s"
                            % (label, [(z["pid"], z["args"]) for z in new_z]))
        if res["leftover"]:
            failures.append("%s tagged children left=%s"
                            % (label, [r["pid"] for r in res["leftover"]]))
            kill_tagged(tag)

    def summarize(label, frames):
        cpu = sum(f["cpu"] for f in frames)
        peak = max(f["maxrss"] for f in frames)
        for i, f in enumerate(frames):
            check_run("%s#%d" % (label, i + 1), f)
        return {"label": label, "frames": len(frames), "cpu": cpu,
                "maxrss": peak, "offset": frames[-1]["offset"]}

    print("wren-perf-bench: %.1f MiB synthetic transcripts, root=%s"
          % (args.size_mb, root))
    try:
        for host in HOSTS:
            tpath = os.path.join(root, "transcript-%s.jsonl" % host)
            actual = write_transcript(tpath, host, size_bytes)
            transcripts[host] = tpath
            cwd = os.path.join(root, "nogit")
            os.makedirs(cwd, exist_ok=True)
            cache = os.path.join(root, "cache-" + host)
            os.makedirs(cache, exist_ok=True)

            cold_frames = run_until_eof(host, tpath, cache, cwd, {}, tag)
            cold = summarize("%s cold" % host, cold_frames)
            if cold["offset"] < actual:
                failures.append("%s cold did not reach EOF (%d/%d)"
                                % (host, cold["offset"], actual))
            hot = summarize("%s hot" % host,
                            [measure(host, tpath, cache, cwd, {}, tag)])
            if host == "agy":
                # control: same 50MB file with a 2s scan budget. The 3s hard
                # wall clock is raised to its test-only max 4.0 so a single
                # 2s-budget frame can finish and write the cache (otherwise
                # the watchdog kills it just before the write).
                cache5 = os.path.join(root, "cache-agy-budget2")
                os.makedirs(cache5, exist_ok=True)
                env5 = {"WREN_AGY_SCAN_BUDGET": "2.0",
                        "WREN_AGY_HARD_LIMIT": "4.0"}
                cold5 = summarize("agy cold@2s",
                                  run_until_eof("agy", tpath, cache5, cwd, env5, tag))
                hot5 = summarize("agy hot@2s",
                                 [measure("agy", tpath, cache5, cwd, env5, tag)])
                rows.extend([cold5, hot5])
                if cold5["offset"] < actual:
                    failures.append("agy cold@2s did not reach EOF")
                if hot5["cpu"] > 0.20 * cold5["cpu"]:
                    failures.append("agy hot@2s CPU %.3fs > 20%% of cold %.3fs"
                                    % (hot5["cpu"], cold5["cpu"]))
            new_size = append_transcript(tpath, host, 1024 * 1024)
            incr_frames = run_until_eof(host, tpath, cache, cwd, {}, tag)
            incr = summarize("%s incr" % host, incr_frames)
            if incr["offset"] < new_size:
                failures.append("%s incr did not reach EOF (%d/%d)"
                                % (host, incr["offset"], new_size))
            rows.extend([cold, hot, incr])
            if hot["cpu"] > 0.20 * cold["cpu"]:
                failures.append("%s hot CPU %.3fs > 20%% of cold %.3fs"
                                % (host, hot["cpu"], cold["cpu"]))
            if incr["cpu"] > 0.20 * cold["cpu"]:
                failures.append("%s incr CPU %.3fs > 20%% of cold %.3fs"
                                % (host, incr["cpu"], cold["cpu"]))

        # resumable scan: 100 MiB per host, 0.8s tool budget, host cancel at 1s.
        # The budget is deliberately below the 1s cancel so the frame can write
        # its checkpoint before SIGTERM lands; a mid-scan cancel cannot save
        # state and would make zero progress (matching the host's lost frame).
        for host in ("cc", "qc"):
            rpath = os.path.join(root, "resume-%s.jsonl" % host)
            rsize = write_transcript(rpath, host, 100 * 1024 * 1024)
            cache_r = os.path.join(root, "resume-cache-" + host)
            os.makedirs(cache_r, exist_ok=True)
            env_r = {"WREN_%s_SCAN_BUDGET" % host.upper(): "0.8"}
            rframes = []
            prev = -1
            for n in range(40):
                res = measure_cancel(host, rpath, cache_r, cwd, env_r, tag, 1.0)
                rframes.append(res)
                check_run("resume %s#%d" % (host, n + 1), res)
                if res["offset"] <= prev:
                    failures.append("resume %s#%d offset did not advance (%d -> %d)"
                                    % (host, n + 1, prev, res["offset"]))
                prev = res["offset"]
                if prev >= rsize:
                    break
            if prev < rsize:
                failures.append("resume %s did not reach EOF (%d/%d)"
                                % (host, prev, rsize))
            rows.append({"label": "resume " + host, "frames": len(rframes),
                         "cpu": sum(f["cpu"] for f in rframes),
                         "maxrss": max(f["maxrss"] for f in rframes),
                         "offset": prev})

        # giant line: a 50 MiB single line between two normal lines must be
        # skipped whole; the surviving totals must equal a control file that
        # contains only the two normal lines.
        for host in ("cc", "qc"):
            gpath = os.path.join(root, "giant-%s.jsonl" % host)
            cpath = os.path.join(root, "giant-ctrl-%s.jsonl" % host)
            env_g = {"WREN_%s_SCAN_BUDGET" % host.upper(): "5.0"}
            if host == "cc":
                normal = [_cc_line(1, random.Random(1)),
                          _cc_line(2, random.Random(2))]
            else:
                normal = [next(gen_records("qc", 1)),
                          next(gen_records("qc", 1, 99))]
            with open(gpath, "w", encoding="utf-8") as fh:
                fh.write(normal[0])
                fh.write('{"junk":"')
                for _ in range(50):
                    fh.write("x" * (1024 * 1024))
                fh.write('"}\n')
                fh.write(normal[1])
            with open(cpath, "w", encoding="utf-8") as fh:
                fh.write(normal[0])
                fh.write(normal[1])
            cache_g = os.path.join(root, "giant-cache-" + host)
            cache_c = os.path.join(root, "giant-ctrl-cache-" + host)
            os.makedirs(cache_g, exist_ok=True)
            os.makedirs(cache_c, exist_ok=True)
            rg = measure(host, gpath, cache_g, cwd, env_g, tag)
            rc = measure(host, cpath, cache_c, cwd, env_g, tag)
            check_run("giant " + host, rg)
            check_run("giant ctrl " + host, rc)
            if rg["offset"] != os.path.getsize(gpath):
                failures.append("giant %s offset %d != size %d"
                                % (host, rg["offset"], os.path.getsize(gpath)))
            if rg["line2"] != rc["line2"]:
                failures.append("giant %s line2 differs from control: %r vs %r"
                                % (host, rg["line2"], rc["line2"]))
            rows.append({"label": "giant " + host, "frames": 1,
                         "cpu": rg["cpu"], "maxrss": rg["maxrss"],
                         "offset": rg["offset"]})

        # git tree cleanup, independent of T203/T175/T176
        git_rows = []
        for host in HOSTS:
            case_tag = "%s-%s" % (tag, host)
            res = run_git_case(host, root, case_tag)
            git_rows.append(("git-timeout", host, res))
            for name, sig in (("TERM", signal.SIGTERM), ("HUP", signal.SIGHUP),
                              ("INT", signal.SIGINT)):
                res = run_git_case(host, root, "%s-%s-%s" % (tag, host, name), sig)
                git_rows.append(("sig-" + name, host, res))
            for label, h, r in git_rows[-4:]:
                want_lines = 2 if label == "git-timeout" else None
                if (r["rc"] != 0 or r["stderr"] or not r["gone"]
                        or r["zombie"]
                        or (want_lines is not None and r["lines"] != want_lines)):
                    failures.append("%s %s rc=%s lines=%s err=%d gone=%s zombie=%s"
                                    % (h, label, r["rc"], r["lines"],
                                       r["stderr"], r["gone"], r["zombie"]))
    finally:
        kill_tagged(tag)
        if not args.keep:
            shutil.rmtree(root, ignore_errors=True)

    print("\n%-12s %-6s %8s %10s %10s %s"
          % ("group", "frames", "cpu_s", "rss_MiB", "offset", "result"))
    for row in rows:
        bad = any(f.startswith(row["label"] + " ") for f in failures)
        print("%-12s %-6d %8.3f %10.1f %10d %s"
              % (row["label"], row["frames"], row["cpu"],
                 row["maxrss"] / (1024.0 * 1024.0), row["offset"],
                 "FAIL" if bad else "PASS"))
    print("\ngit tree cleanup:")
    for label, host, res in git_rows:
        print("  %-4s %-11s rc=%d lines=%d stderr=%d gone=%s"
              % (host, label, res["rc"], res["lines"], res["stderr"],
                 res["gone"]))

    if failures:
        print("\nFAIL (%d):" % len(failures))
        for f in failures:
            print("  - " + f)
        return 1
    print("\nPASS: all performance/resource criteria met")
    return 0


if __name__ == "__main__":
    sys.exit(main())
