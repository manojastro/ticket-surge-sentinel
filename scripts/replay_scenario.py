"""Replay one scenario (or all) and report detection lead time on synthetic data."""

import argparse
import asyncio
import json
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sentinel.replay import print_all, replay  # noqa: E402
from sentinel.scenarios import SCENARIO_NAMES  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", nargs="?", choices=SCENARIO_NAMES)
    parser.add_argument("--llm", choices=("rules", "bedrock"), default="rules")
    args = parser.parse_args()
    if not args.scenario:
        return print_all()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        result = asyncio.run(replay(args.scenario, Path(folder), llm=args.llm))
    print(json.dumps(asdict(result), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
