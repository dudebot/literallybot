"""Apply each source mutation from mutations.py, run the target test, restore.

Usage (from the repo root):
    python docs/test-audit/run_mutations.py PYTHON OUTPUT.json [--skip-deleted] [--only SUBSTRING ...]

PYTHON is the interpreter that has pytest installed. results_before.json is
the run on the original suite; results_after.json is the run on the pruned
suite (--skip-deleted, since deleted tests no longer exist). Every mutation is reverted with `git checkout`
and the run aborts if any non-test source is left modified.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).parent))
from mutations import AUDIT  # noqa: E402



def source_clean():
    out = subprocess.run(["git", "status", "--porcelain", "--", "core", "cogs", "bot.py"],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return out.strip() == ""


def scrub(text):
    """Keep machine paths and usernames out of the committed results."""
    text = re.sub(r"/tmp/pytest-of-[^/\s]+/\S*", "<tmp>", text)
    return text.replace(str(Path.home()), "~")


def run_test(python, node):
    # A fresh bytecode cache per run: a same-size edit within the same second
    # could otherwise import the stale .pyc of the unmutated source.
    with tempfile.TemporaryDirectory() as cache:
        env = dict(os.environ, PYTHONPYCACHEPREFIX=cache, PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run(
            ["timeout", "120", python, "-m", "pytest", "-q", "-p", "no:cacheprovider", node],
            cwd=ROOT, capture_output=True, text=True, env=env)
    lines = [l for l in proc.stdout.splitlines() if l.strip()]
    tail = lines[-1] if lines else ""
    # The first assertion/exception line pytest prints, so a kill can be
    # checked against the intended assertion rather than an import error.
    first_error = next((l.strip(" |") for l in lines
                        if l.startswith("E ") or "AssertionError" in l), "")
    return proc.returncode, scrub(tail + (" | " + first_error if first_error else ""))[:300]


def main():
    python = sys.argv[1]
    output = Path(sys.argv[2])
    skip_deleted = "--skip-deleted" in sys.argv[3:]
    # --only reruns matching tests and keeps the other entries of OUTPUT.
    only = [a for i, a in enumerate(sys.argv) if i > 0 and sys.argv[i - 1] == "--only"]
    results = json.loads(output.read_text()) if only and output.exists() else {}
    assert source_clean(), "source tree is dirty before starting"
    for entry in AUDIT:
        node = entry["test"]
        if skip_deleted and entry["verdict"] == "delete":
            continue
        if only and not any(o in node for o in only):
            continue
        rc, tail = run_test(python, node)
        record = {"baseline": "pass" if rc == 0 else f"FAIL rc={rc}: {tail}", "mutations": []}
        for m in entry["mutations"]:
            path = ROOT / m["file"]
            raw = path.read_bytes()
            original = raw.decode("utf-8").replace("\r\n", "\n")
            count = original.count(m["old"])
            if count != 1:
                record["mutations"].append({"desc": m["desc"], "result": f"BAD MUTATION (matches={count})"})
                continue
            try:
                path.write_text(original.replace(m["old"], m["new"]), encoding="utf-8")
                rc, tail = run_test(python, node)
            finally:
                path.write_bytes(raw)  # restore the exact original bytes
            assert source_clean(), f"source left dirty after {m['desc']}"
            result = "survived" if rc == 0 else ("killed" if rc == 1 else f"error rc={rc}")
            record["mutations"].append({"desc": m["desc"], "result": result, "detail": tail})
            print(f"{node}: {m['desc']}: {result} ({tail})", flush=True)
        results[node] = record
    output.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
