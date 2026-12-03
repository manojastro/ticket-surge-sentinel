"""Write the synthetic baseline to data/mock/base (fixed seed)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sentinel.datagen import generate  # noqa: E402
from sentinel.settings import ROOT  # noqa: E402

if __name__ == "__main__":
    target = ROOT / "data" / "mock" / "base"
    generate(target)
    print(f"Synthetic baseline written to {target}")
