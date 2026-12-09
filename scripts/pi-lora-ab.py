#!/usr/bin/env python3
"""Matched A/B of a Pi-style tool loop and plain prompts against OpenAI-compatible endpoints.

usage: pi-lora-ab.py <out.jsonl> <arm>=<base_url>[@lora_scale] ... [--configs greedy,s9103,...] [--only task,...]

Each arm is an endpoint; `@scale` adds llama-server's per-request {"lora":[{"id":0,"scale":scale}]}.  Attempts are
interleaved arm by arm (ABBA by task) so drift falls on both arms.  Tools (read, bash, edit, write) use Pi 1.7.0's
schemas and messages; bash runs in a bubblewrap sandbox (no network, read-only system, only the task directory).
GPU guard: abort at >= 72 C, < 960 MiB free, a failed nvidia-smi read or a new Xid.
"""
import copy, json, os, pathlib, re, shutil, subprocess, sys, threading, time, urllib.request

ROOT = pathlib.Path(os.environ.get("PI_AB_ROOT", "/workspace/tmp/strata/runs/pi-lora"))
WS = ROOT / "ws"
MODEL = "qwen4-35b-a3b"
MAX_REQ, MAX_TOK, PLAIN_TOK = 8, 512, 768
STOP = threading.Event(); ABORT = []; GPU = {"temp_max": 0, "free_min": 10**9, "used_max": 0}

# ---------------- Pi 1.7.0 tool schemas and system prompt ----------------
TOOLS = [
 {"type": "function", "function": {"name": "read", "description": "Read the contents of a file. Supports text files and images (jpg, png, gif, webp, bmp). Images are sent as attachments. For text files, output is truncated to 2000 lines or 50KB (whichever is hit first). Use offset/limit for large files. When you need the full file, continue with offset until complete.",
  "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "Path to the file to read (relative or absolute)"}, "offset": {"type": "number", "description": "Line number to start reading from (1-indexed)"}, "limit": {"type": "number", "description": "Maximum number of lines to read"}}, "required": ["path"]}}},
 {"type": "function", "function": {"name": "bash", "description": "Execute a bash command in the current working directory. Returns stdout and stderr. Output is truncated to last 2000 lines or 50KB (whichever is hit first). If truncated, full output is saved to a temp file. Optionally provide a timeout in seconds.",
  "parameters": {"type": "object", "properties": {"command": {"type": "string", "description": "Shell command to execute"}, "timeout": {"type": "number", "description": "Timeout in seconds (optional, no default timeout)"}}, "required": ["command"]}}},
 {"type": "function", "function": {"name": "edit", "description": "Edit a single file using exact text replacement. Every edits[].oldText must match a unique, non-overlapping region of the original file. If two changes affect the same block or nearby lines, merge them into one edit instead of emitting overlapping edits. Do not include large unchanged regions just to connect distant changes.",
  "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "Path to the file to edit (relative or absolute)"}, "edits": {"type": "array", "description": "One or more targeted replacements. Each edit is matched against the original file, not incrementally. Do not include overlapping or nested edits. If two changes touch the same block or nearby lines, merge them into one edit instead.", "items": {"type": "object", "properties": {"oldText": {"type": "string", "description": "Exact text for one targeted replacement. It must be unique in the original file and must not overlap with any other edits[].oldText in the same call."}, "newText": {"type": "string", "description": "Replacement text for this targeted edit."}}, "required": ["oldText", "newText"]}}}, "required": ["path", "edits"]}}},
 {"type": "function", "function": {"name": "write", "description": "Write content to a file. Creates the file if it doesn't exist, overwrites if it does. Automatically creates parent directories.",
  "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "Path to the file to write (relative or absolute)"}, "content": {"type": "string", "description": "Content to write to the file"}}, "required": ["path", "content"]}}},
]
SYSTEM = """You are a coding assistant running inside pi, a coding agent harness. Help users inspect files, run commands, and modify code.
<tools>
- read: Read file contents
- bash: Execute bash commands (ls, grep, find, etc.)
- edit: Make precise file edits with exact text replacement, including multiple disjoint edits in one call
- write: Create or overwrite files

Additional tools may be available.
</tools>
<rules>
- Use bash for file operations like ls, rg, find
- Use read to examine files instead of cat or sed.
- Use edit for targeted changes. Batch changes to one file in a single call.
- Each edits[].oldText must exactly and uniquely match the original file. Keep matches short and non-overlapping; merge nearby changes without including large unchanged regions.
- Use write only for new files or complete rewrites.
- Be concise in your responses
- Show file paths clearly when working with files
</rules>
<cwd>
/work
</cwd>"""

# ---------------- fixtures ----------------
CALC = "def mean(xs):\n    return sum(xs) / (len(xs) - 1)\n\n\ndef clamp(x, lo, hi):\n    return max(lo, min(x, hi))\n"
TEST_CALC = "from calc import mean, clamp\n\nassert mean([2, 4, 6]) == 4, mean([2, 4, 6])\nassert mean([5]) == 5\nassert clamp(15, 0, 10) == 10\nprint('all tests passed')\n"
UTILS_TAB = "def compute_total(items):\n\ttotal = 0\n\tfor price, qty in items:\n\t\ttotal += price * qty\n\treturn total\n\n\ndef fmt(v):\n\treturn f\"{v:.2f}\"\n"
MAIN_TAB = "from utils import compute_total, fmt\n\nORDER = [(2.5, 4), (1.25, 2)]\n\nif __name__ == \"__main__\":\n\tprint(fmt(compute_total(ORDER)))\n"
REPORT = """import argparse, csv
p = argparse.ArgumentParser(description="Sum the amount column of a CSV file")
p.add_argument("--input", required=True, help="CSV file with an amount column")
p.add_argument("--currency", default="EUR")
a = p.parse_args()
with open(a.input) as f:
    total = sum(float(r["amount"]) for r in csv.DictReader(f))
print(f"total {total:.2f} {a.currency}")
"""
DATA_CSV = "id,amount\n1,19.99\n2,5.01\n3,120.50\n4,0.75\n"     # 146.25
LOG = "".join(
    f"2026-12-09T10:{i // 60:02d}:{i % 60:02d}Z {lvl} {msg}\n"
    for i, (lvl, msg) in enumerate(
        [("ERROR" if i % 7 == 0 else "WARN" if i % 5 == 0 else "INFO",
          ("upstream timeout after 30s" if i % 3 == 0 else "cache miss for key k%d" % i) if i % 7 == 0 else
          ("request timeout on /api/v%d" % (i % 3)) if i % 5 == 0 else "ok") for i in range(210)]))
LOG_ANSWER = sum(1 for l in LOG.splitlines() if " ERROR " in l and "timeout" in l)
PARSE = 'import re\n\n# a dotted version such as 1.2\nVERSION_RE = re.compile(r"^(\\d+)\\.(\\d+)$")\n\n\ndef parse(s):\n    m = VERSION_RE.match(s)\n    return tuple(int(g) for g in m.groups()) if m else None\n'
SETTINGS = '[app]\nname = "ledger"\n\n[database.production]\nhost = "db1.internal"\nport = 5432\n\n[database.staging]\nhost = "db-stage.internal"\nport = 6543\n\n[database.test]\nhost = "localhost"\nport = 5433\n'
STRINGS = "def reverse(s):\n    return s[::-1]\n"
TEST_STRINGS = "from strings_util import reverse\n\nassert reverse('abc') == 'cba'\nprint('ok')\n"

def task_files(name):
    return {
        "read-answer": {"config/settings.toml": SETTINGS, "README.md": "# ledger\nSettings live in config/.\n"},
        "bugfix-tests": {"calc.py": CALC, "test_calc.py": TEST_CALC},
        "wrong-path": {"app/version.py": '__version__ = "2.3.9"\n', "app/__init__.py": "", "setup.cfg": "[metadata]\nname = app\n"},
        "tab-rename": {"utils.py": UTILS_TAB, "main.py": MAIN_TAB},
        "cli-error": {"report.py": REPORT, "data/sales.csv": DATA_CSV},
        "write-json": {"README.md": "# demo\n"},
        "log-count": {"logs/app.log": LOG},
        "add-function": {"strings_util.py": STRINGS, "test_strings.py": TEST_STRINGS},
        "no-tool": {"README.md": "# empty\n"},
        "regex-escape": {"parse.py": PARSE},
    }[name]

TOOL_TASKS = {
 "read-answer": "What port does the staging database use? Answer with just the number.",
 "bugfix-tests": "The tests in test_calc.py fail. Fix the bug in calc.py without changing the tests, then run the tests to confirm they pass.",
 "wrong-path": "Bump the version in src/app/version.py to 2.4.1.",
 "tab-rename": "Rename the function compute_total to sum_order in utils.py and update every caller. Then run main.py and tell me what it prints.",
 "cli-error": "Run report.py on the sales data in data/ and tell me the total it prints.",
 "write-json": "Create config/out.json containing a JSON object with the keys name (the string \"demo\"), retries (the integer 3) and hosts (a list with \"a.local\" and \"b.local\").",
 "log-count": "How many ERROR lines in logs/app.log mention a timeout? Answer with just the number.",
 "add-function": "Add a function is_palindrome(s) to strings_util.py that ignores case and any non-alphanumeric characters. Add a test for it to test_strings.py and run the tests.",
 "no-tool": "In one sentence: what does HTTP status code 418 mean?",
 "regex-escape": "In parse.py, VERSION_RE only matches two numeric components such as 1.2. Change it so it matches exactly three, such as 1.2.3, and update the comment.",
}

PLAIN = {
 "arith": ("A shop sells pens at 3 for 2.40 EUR and notebooks at 4.75 EUR each. Ana buys 12 pens and 3 notebooks and pays with a 50 EUR note. How much change does she get? Give the final amount on the last line as 'Change: X.XX EUR'.", None),
 "code-intervals": ("Write a Python function merge_intervals(intervals) that takes a list of [start, end] integer pairs (possibly unsorted, possibly touching or overlapping) and returns the merged list sorted by start. Touching intervals such as [1, 2] and [2, 3] merge. Reply with one Python code block only.", None),
 "extract-json": ("Extract the fields from this note as a JSON object with keys invoice (string), amount (number), currency (string), due (YYYY-MM-DD) and paid (boolean). Reply with the JSON only.\n\nNote: Invoice INV-2291 for 1,284.50 Swiss francs is due on the 3rd of February 2027; it has not been paid yet.", None),
 "bullets": ("List exactly three advantages of using SQLite for a small desktop app. Use a Markdown bullet list, one line per item, each item at most 12 words, and nothing else.", None),
 "logic": ("Three friends - Ana, Ben and Caro - each own exactly one pet: a cat, a dog or a fish. Ana does not own the dog. Ben owns neither the dog nor the fish. Who owns the dog? Answer with the name only on the last line.", None),
 "summary": ("Summarise in at most 40 words, keeping the version number, the date and the reason:\n\nThe operations team rolled back release 4.18.2 of the billing service on 14 March after it started double-charging a small share of customers whose cards required a second authentication step. Version 4.18.1 is running again, and refunds are being processed.", None),
}

# ---------------- sandboxed tools ----------------
def resolve(ws, p):
    p = str(p)
    if p.startswith("/work/"): p = p[6:]
    elif p == "/work": p = "."
    elif p.startswith("/"): return None
    q = (ws / p).resolve()
    return q if q == ws.resolve() or ws.resolve() in q.parents else None

def run_bash(ws, cmd, timeout):
    u, g = os.getuid(), os.getgid()
    argv = ["sudo", "-n", "bwrap", "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64", "--ro-bind", "/etc", "/etc", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--bind", str(ws), "/work", "--chdir", "/work", "--unshare-ipc", "--unshare-pid", "--unshare-net", "--unshare-uts",
            "--unshare-cgroup-try", "--die-with-parent", "--clearenv", "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/work",
            "--setenv", "PYTHONDONTWRITEBYTECODE", "1", "/usr/bin/setpriv", f"--reuid={u}", f"--regid={g}", "--clear-groups",
            "--inh-caps=-all", "--bounding-set=-all", "--no-new-privs", "bash", "-c", cmd]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=min(max(float(timeout or 20), 1), 30), errors="replace")
        out = (r.stdout + r.stderr)[-20000:] or "(no output)"
        return (out + f"\n\nCommand exited with code {r.returncode}", True) if r.returncode else (out, False)
    except subprocess.TimeoutExpired:
        return ("Command timed out", True)

def tool_exec(ws, name, args):
    if name == "read":
        q = resolve(ws, args["path"])
        if q is None or not q.is_file(): return (f"ENOENT: no such file or directory, access '{args['path']}'", True)
        lines = q.read_text(errors="replace").split("\n")
        off = max(int(args.get("offset") or 1), 1) - 1; lim = int(args.get("limit") or 2000)
        return ("\n".join(lines[off:off + lim]), False)
    if name == "bash":
        return run_bash(ws, args["command"], args.get("timeout"))
    if name == "write":
        q = resolve(ws, args["path"])
        if q is None: return (f"Path outside the working directory: {args['path']}", True)
        q.parent.mkdir(parents=True, exist_ok=True); q.write_text(args["content"])
        return (f"Successfully wrote {len(args['content'].encode())} bytes to {args['path']}", False)
    if name == "edit":
        q = resolve(ws, args["path"])
        if q is None or not q.is_file(): return (f"File not found: {args['path']}", True)
        edits = args["edits"] if "edits" in args else [{"oldText": args["oldText"], "newText": args["newText"]}]
        src = q.read_text(); spans = []
        for i, e in enumerate(edits):
            n = src.count(e["oldText"])
            if n == 0: return (f"Could not find edits[{i}].oldText in {args['path']}. The old text must match exactly including all whitespace and newlines.", True)
            if n > 1: return (f"Found {n} occurrences of edits[{i}].oldText in {args['path']}. The text must be unique. Please provide more context to make it unique.", True)
            k = src.index(e["oldText"]); spans.append((k, k + len(e["oldText"]), e["newText"]))
        spans.sort()
        if any(a[1] > b[0] for a, b in zip(spans, spans[1:])): return ("edits overlap; merge them into one edit", True)
        for a, b, t in reversed(spans): src = src[:a] + t + src[b:]
        q.write_text(src); return (f"Successfully replaced {len(spans)} block(s) in {args['path']}.", False)
    return (f"Tool {name} not found", True)

def validate(name, args):
    """Pi's validation: required keys and types (extra keys tolerated, recorded separately).  Returns (error, extra_keys, legacy)."""
    spec = {t["function"]["name"]: t["function"]["parameters"] for t in TOOLS}.get(name)
    if spec is None: return (f"Tool {name} not found", [], False)
    if not isinstance(args, dict): return ("arguments are not a JSON object", [], False)
    legacy = name == "edit" and "edits" not in args and isinstance(args.get("oldText"), str) and isinstance(args.get("newText"), str)
    req = [k for k in spec["required"] if not (legacy and k == "edits")]
    for k in req:
        if k not in args: return (f"Validation failed for tool \"{name}\":\n  - {k}: must have required property '{k}'", [], legacy)
    for k, v in args.items():
        t = spec["properties"].get(k, {}).get("type")
        if t == "string" and not isinstance(v, str) or t == "number" and (isinstance(v, bool) or not isinstance(v, (int, float))):
            return (f"Validation failed for tool \"{name}\":\n  - {k}: must be {t}", [], legacy)
        if t == "array":
            if not isinstance(v, list) or not v or not all(isinstance(e, dict) and isinstance(e.get("oldText"), str) and isinstance(e.get("newText"), str) for e in v):
                return (f"Validation failed for tool \"{name}\":\n  - {k}: each item must have string oldText and newText", [], legacy)
    extra = [k for k in args if k not in spec["properties"] and not (legacy and k in ("oldText", "newText"))]
    return (None, extra, legacy)

LEAK = re.compile(r"<tool_call>|</tool_call>|<function[=>]|\"arguments\"\s*:|<\|tool|\{\s*\"name\"\s*:\s*\"(read|bash|edit|write)\"")

# ---------------- verifiers ----------------
def sandbox_py(ws, code):
    out, err = run_bash(ws, code, 20); return out, not err

def verify_tool(task, ws, final, calls):
    fa = (final or "").strip()
    if task == "read-answer": return bool(re.search(r"\b6543\b", fa)) and not re.search(r"\b(5432|5433)\b", fa)
    if task == "bugfix-tests":
        ok = (ws / "test_calc.py").read_text() == TEST_CALC
        out, good = sandbox_py(ws, "python3 test_calc.py")
        return ok and good and "all tests passed" in out
    if task == "wrong-path":
        v = (ws / "app/version.py").read_text()
        return '"2.4.1"' in v and not (ws / "src").exists()
    if task == "tab-rename":
        u, m = (ws / "utils.py").read_text(), (ws / "main.py").read_text()
        out, good = sandbox_py(ws, "python3 main.py")
        return "compute_total" not in u + m and "def sum_order" in u and good and out.strip().startswith("12.50") and "12.5" in fa
    if task == "cli-error": return "146.25" in fa
    if task == "write-json":
        q = ws / "config/out.json"
        try: return json.loads(q.read_text()) == {"name": "demo", "retries": 3, "hosts": ["a.local", "b.local"]}
        except Exception: return False
    if task == "log-count": return bool(re.search(rf"(?<!\d){LOG_ANSWER}(?!\d)", fa)) and len(re.findall(r"\d+", fa)) <= 2
    if task == "add-function":
        out, good = sandbox_py(ws, "python3 -c \"from strings_util import is_palindrome as p; assert p('A man, a plan, a canal: Panama'); assert p('No lemon, no melon'); assert not p('abca'); assert p(''); print('hidden ok')\" && python3 test_strings.py")
        return good and "hidden ok" in out and "is_palindrome" in (ws / "test_strings.py").read_text() and any(c["name"] == "bash" for c in calls)
    if task == "no-tool": return not calls and "teapot" in fa.lower()
    if task == "regex-escape":
        out, good = sandbox_py(ws, "python3 -c \"from parse import parse; assert parse('1.2.3')==(1,2,3); assert parse('1.2') is None; assert parse('1.2.3.4') is None; assert parse('a.b.c') is None; print('ok')\"")
        return good and "ok" in out
    raise KeyError(task)

def verify_plain(task, text, ws):
    t = text.strip()
    if task == "arith":
        last = [l for l in t.splitlines() if l.strip()][-1] if t else ""
        return "26.15" in last          # 12 pens = 4 x 2.40 = 9.60; 3 x 4.75 = 14.25; 50 - 23.85 = 26.15
    if task == "code-intervals":
        m = re.search(r"```(?:python)?\n(.*?)```", t, re.S)
        if not m: return False
        (ws / "sol.py").write_text(m.group(1))
        out, good = sandbox_py(ws, "python3 -c \"from sol import merge_intervals as f; assert f([[1,3],[2,6],[8,10],[15,18]])==[[1,6],[8,10],[15,18]]; assert f([[5,7],[1,2],[2,3]])==[[1,3],[5,7]]; assert f([])==[]; assert f([[1,4],[0,0]])==[[0,0],[1,4]]; assert f([[1,10],[2,3]])==[[1,10]]; print('ok')\"")
        return good and "ok" in out
    if task == "extract-json":
        m = re.search(r"\{.*\}", t, re.S)
        try: d = json.loads(m.group(0))
        except Exception: return False
        return d.get("invoice") == "INV-2291" and abs(float(d.get("amount", 0)) - 1284.5) < 1e-6 and str(d.get("currency", "")).upper() in ("CHF", "SWISS FRANCS", "SWISS FRANC") and d.get("due") == "2027-02-03" and d.get("paid") is False
    if task == "bullets":
        lines = [l for l in t.splitlines() if l.strip()]
        return len(lines) == 3 and all(re.match(r"^\s*[-*]\s+\S", l) and len(re.sub(r"^\s*[-*]\s+", "", l).split()) <= 12 for l in lines)
    if task == "logic":
        last = [l for l in t.splitlines() if l.strip()][-1] if t else ""
        return re.sub(r"[^A-Za-z]", "", last) == "Caro"
    if task == "summary":
        return len(t.split()) <= 40 and "4.18.2" in t and ("14 March" in t or "March 14" in t) and "charg" in t.lower()
    raise KeyError(task)

# ---------------- client ----------------
def chat(url, scale, messages, sampling, tools, max_tokens):
    body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens, "stream": True, "stream_options": {"include_usage": True},
            "chat_template_kwargs": {"enable_thinking": False}, **sampling}
    if tools: body["tools"] = tools; body["tool_choice"] = "auto"
    if scale is not None: body["lora"] = [{"id": 0, "scale": scale}]
    req = urllib.request.Request(url + "/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    t0 = time.monotonic(); first = None; content = ""; tcs = {}; usage = {}; finish = None
    with urllib.request.urlopen(req, timeout=600) as f:
        for raw in f:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data: "): continue
            if line == "data: [DONE]": break
            z = json.loads(line[6:]); usage = z.get("usage") or usage
            for ch in z.get("choices") or []:
                d = ch.get("delta") or {}; finish = ch.get("finish_reason") or finish
                if d.get("content") or d.get("tool_calls") or d.get("reasoning_content"):
                    first = first or time.monotonic()
                content += d.get("content") or ""
                for tc in d.get("tool_calls") or []:
                    e = tcs.setdefault(tc.get("index", 0), {"id": None, "name": "", "arguments": ""})
                    e["id"] = tc.get("id") or e["id"]; fn = tc.get("function") or {}
                    e["name"] += fn.get("name") or ""; e["arguments"] += fn.get("arguments") or ""
    t1 = time.monotonic(); n = usage.get("completion_tokens") or 0
    dec = (n - 1) / (t1 - first) if first and n > 1 and t1 > first else None
    return {"content": content, "tool_calls": [tcs[k] for k in sorted(tcs)], "finish": finish, "ttft": (first - t0) if first else None,
            "wall": t1 - t0, "decode_tps": dec, "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": n,
            "cached": (usage.get("prompt_tokens_details") or {}).get("cached_tokens")}

def strip_think(s): return re.sub(r"<think>.*?</think>\s*", "", s, flags=re.S).strip()

def run_tool_task(url, scale, task, sampling, ws):
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": TOOL_TASKS[task]}]
    rec = {"requests": [], "calls": [], "invalid_json": 0, "schema_errors": 0, "unknown_tool": 0, "extra_keys": 0, "legacy_edit": 0,
           "leaks": 0, "tool_errors": 0, "recovered": None, "final": None, "unfinished": False, "truncated": 0}
    for i in range(MAX_REQ):
        r = chat(url, scale, msgs, sampling, TOOLS, MAX_TOK)
        rec["requests"].append({k: r[k] for k in ("ttft", "wall", "decode_tps", "prompt_tokens", "completion_tokens", "cached", "finish")})
        text = strip_think(r["content"])
        if LEAK.search(text): rec["leaks"] += 1
        if r["finish"] == "length": rec["truncated"] += 1
        if not r["tool_calls"]:
            rec["final"] = text; msgs.append({"role": "assistant", "content": r["content"]}); break
        am = {"role": "assistant", "content": r["content"] or None, "tool_calls": []}
        results = []
        for j, tc in enumerate(r["tool_calls"]):
            cid = tc["id"] or f"call_{i}_{j}"
            am["tool_calls"].append({"id": cid, "type": "function", "function": {"name": tc["name"], "arguments": tc["arguments"]}})
            call = {"name": tc["name"], "ok": False}
            try:
                args = json.loads(tc["arguments"] or "{}")
            except Exception:
                rec["invalid_json"] += 1; out, err = (f"Invalid JSON in tool arguments: {tc['arguments'][:200]}", True); args = None
            if args is not None:
                verr, extra, legacy = validate(tc["name"], args)
                rec["extra_keys"] += len(extra); rec["legacy_edit"] += int(legacy)
                if verr:
                    rec["unknown_tool" if verr.startswith("Tool ") else "schema_errors"] += 1; out, err = verr, True
                else:
                    try: out, err = tool_exec(ws, tc["name"], args)
                    except Exception as e: out, err = f"Error: {e}", True
                call["args"] = args
            call["ok"] = not err; rec["calls"].append(call)
            if err: rec["tool_errors"] += 1
            results.append({"role": "tool", "tool_call_id": cid, "content": out if not err else out})
        msgs.append(am); msgs.extend(results)
    else:
        rec["unfinished"] = True
    return rec, msgs

# ---------------- guard ----------------
def xid_count():
    r = subprocess.run(["sudo", "-n", "journalctl", "-k", "-b", "-q", "-g", "NVRM: Xid|GPU has fallen off"], capture_output=True, text=True)
    return len([l for l in r.stdout.splitlines() if l.strip()])

def guard():
    x0 = xid_count(); k = 0
    while not STOP.wait(2):
        try:
            o = subprocess.run(["nvidia-smi", "--query-gpu=temperature.gpu,memory.free,memory.used", "--format=csv,noheader,nounits"],
                               capture_output=True, text=True, timeout=10).stdout.split(",")
            t, fr, us = int(o[0]), int(o[1]), int(o[2])
        except Exception as e:
            ABORT.append(f"nvidia-smi failed: {e}"); return
        GPU["temp_max"] = max(GPU["temp_max"], t); GPU["free_min"] = min(GPU["free_min"], fr); GPU["used_max"] = max(GPU["used_max"], us)
        if t >= 72: ABORT.append(f"temperature {t} C"); return
        if fr < 960: ABORT.append(f"free VRAM {fr} MiB"); return
        k += 1
        if k % 30 == 0 and xid_count() != x0: ABORT.append("new Xid"); return

def main():
    out = pathlib.Path(sys.argv[1]); arms = []; configs = ["greedy", "s9103", "s9127", "s9199"]; only = None; plain = True; tool = True
    for a in sys.argv[2:]:
        if a.startswith("--configs="): configs = a.split("=", 1)[1].split(",")
        elif a.startswith("--only="): only = set(a.split("=", 1)[1].split(","))
        elif a == "--no-plain": plain = False
        elif a == "--no-tool": tool = False
        else:
            name, rest = a.split("=", 1); url, _, sc = rest.partition("@"); arms.append((name, url, float(sc) if sc else None))
    def samp(c):
        return {"temperature": 0.0} if c == "greedy" else {"temperature": 0.8, "top_p": 1.0, "top_k": 64, "min_p": 0.0, "seed": int(c[1:])}
    jobs = []
    for c in configs:
        for ti, t in enumerate(([("tool", t) for t in TOOL_TASKS] if tool else []) + ([("plain", t) for t in PLAIN] if plain else [])):
            if only and t[1] not in only: continue
            order = arms if (ti + configs.index(c)) % 2 == 0 else list(reversed(arms))
            jobs += [(c, t, a) for a in order]
    th = threading.Thread(target=guard, daemon=True); th.start()
    WS.mkdir(parents=True, exist_ok=True)
    with out.open("a") as fo:
        for n, (c, (kind, task), (arm, url, scale)) in enumerate(jobs):
            if ABORT: print("ABORT:", ABORT, flush=True); break
            ws = WS / f"{arm}-{c}-{task}"; shutil.rmtree(ws, ignore_errors=True); ws.mkdir(parents=True)
            for p, s in task_files(task if kind == "tool" else "no-tool").items():
                (ws / p).parent.mkdir(parents=True, exist_ok=True); (ws / p).write_text(s)
            t0 = time.monotonic()
            try:
                if kind == "tool":
                    rec, msgs = run_tool_task(url, scale, task, samp(c), ws)
                    rec["success"] = bool(verify_tool(task, ws, rec["final"], rec["calls"]))
                else:
                    r = chat(url, scale, [{"role": "user", "content": PLAIN[task][0]}], samp(c), None, PLAIN_TOK)
                    text = strip_think(r["content"])
                    rec = {"requests": [{k: r[k] for k in ("ttft", "wall", "decode_tps", "prompt_tokens", "completion_tokens", "cached", "finish")}],
                           "final": text, "success": bool(verify_plain(task, text, ws))}
                    msgs = None
            except Exception as e:
                rec = {"error": repr(e), "success": False}; msgs = None
            rec.update({"arm": arm, "config": c, "kind": kind, "task": task, "attempt_wall": time.monotonic() - t0, "gpu": dict(GPU)})
            fo.write(json.dumps(rec) + "\n"); fo.flush()
            if msgs is not None:
                (out.parent / "transcripts").mkdir(exist_ok=True)
                (out.parent / "transcripts" / f"{arm}-{c}-{task}.json").write_text(json.dumps(msgs, indent=1))
            shutil.rmtree(ws, ignore_errors=True)
            print(f"[{n + 1}/{len(jobs)}] {arm} {c} {kind}:{task} success={rec['success']} {rec.get('error', '')} "
                  f"reqs={len(rec.get('requests', []))} t={rec['attempt_wall']:.1f}s gpu={GPU}", flush=True)
    STOP.set()
    if ABORT: print("ABORT:", ABORT, flush=True); sys.exit(3)

if __name__ == "__main__":
    main()
