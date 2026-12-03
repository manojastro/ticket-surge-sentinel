"""Cross-platform task runner: python scripts/tasks.py <command>."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV_PY = ROOT / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def run(*args: str) -> int:
    return subprocess.call([str(VENV_PY), *args], cwd=ROOT)


def setup() -> int:
    if not VENV_PY.exists():
        code = subprocess.call([sys.executable, "-m", "venv", str(ROOT / ".venv")])
        if code:
            return code
    return run("-m", "pip", "install", "-q", "-r", "requirements.txt")


COMMANDS = {
    "setup": lambda rest: setup(),
    "test": lambda rest: run("-m", "pytest", "-q", *rest),
    "demo": lambda rest: run("scripts/run_demo.py", *rest),
    "run": lambda rest: run("scripts/run_demo.py", "--keep", *rest),
    "verify-audit": lambda rest: run("-m", "sentinel.audit", *rest),
    "replay": lambda rest: run("scripts/replay_scenario.py", *rest),
    "bedrock-check": lambda rest: run("scripts/bedrock_check.py", *rest),
    "submission": lambda rest: run("scripts/build_submission.py", *rest),
}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print("usage: python scripts/tasks.py " + "|".join(COMMANDS))
        sys.exit(2)
    sys.exit(COMMANDS[sys.argv[1]](sys.argv[2:]))
