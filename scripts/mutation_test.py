"""Break the code in small ways and list the breakages that no test notices.

Usage: mutation_test.py [FILE ...]   (default: files changed since origin/main)
"""
import subprocess
import sys
import tempfile
from configparser import ConfigParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MUTMUT = [sys.executable, "-m", "mutmut"]
UNNOTICED = ("survived", "no tests", "timeout", "suspicious")


def git(*arguments):
    return subprocess.run(["git", *arguments], cwd=ROOT, check=True, capture_output=True, text=True).stdout.split("\n")


def chosen_files(arguments):
    files = arguments or git("diff", "--name-only", "--diff-filter=d", "origin/main")
    return [name for name in files if name.endswith(".py") and name.startswith(("cogs/", "core/"))]


def copy_sources(target):
    for name in filter(None, git("ls-files", "-co", "--exclude-standard")):
        if (ROOT / name).is_file():
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            (target / name).write_bytes((ROOT / name).read_bytes())


def main():
    if {"-h", "--help"} & set(sys.argv):
        print(__doc__.strip())
        return 0
    files = chosen_files(sys.argv[1:])
    if not files:
        print("No changed files in cogs/ or core/. Name one to test it.")
        return 0
    with tempfile.TemporaryDirectory(prefix="mutation-") as directory:
        copy = Path(directory)
        copy_sources(copy)
        settings = ConfigParser()
        settings.read(copy / "setup.cfg")
        settings["mutmut"]["only_mutate"] = "\n" + "\n".join(files)
        with open(copy / "setup.cfg", "w") as output:
            settings.write(output)
        print(f"Breaking {', '.join(files)} one change at a time...", flush=True)
        run = subprocess.run([*MUTMUT, "run", "--max-children", "6"], cwd=copy, capture_output=True, text=True)
        if run.returncode:
            print(run.stdout[-3000:], run.stderr[-3000:])
            return run.returncode
        results = subprocess.run([*MUTMUT, "results", "--all", "true"], cwd=copy, check=True, capture_output=True, text=True)
        rows = [line.strip().rsplit(": ", 1) for line in results.stdout.splitlines() if ": " in line]
        unnoticed = [(name, status) for name, status in rows if status in UNNOTICED]
        for name, status in unnoticed:
            shown = subprocess.run([*MUTMUT, "show", name], cwd=copy, capture_output=True, text=True).stdout
            print(f"\n{status}: {name}")
            print("\n".join(line for line in shown.splitlines()
                            if line[:1] in "+-" and not line.startswith(("+++", "---"))))
        print(f"\n{len(rows)} breakages tried, {len(rows) - len(unnoticed)} noticed, {len(unnoticed)} not.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
