"""Serve the demo dashboard on localhost. `--keep` resumes the previous run."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn  # noqa: E402

from sentinel.api.app import create_app  # noqa: E402
from sentinel.settings import load_settings  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="resume the previous run")
    parser.add_argument("--auto", action="store_true", help="replay all scenarios and print a table")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.auto:
        from sentinel.replay import print_all

        return print_all()
    settings = load_settings()
    if not args.keep:
        (settings.data_dir / "scenario.json").unlink(missing_ok=True)
    print(f"Dashboard: http://localhost:{args.port}/incidents  (assessor: {settings.llm})")
    uvicorn.run(create_app(settings), host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
