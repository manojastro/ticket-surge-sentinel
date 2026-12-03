"""Read the synthetic data directory: baseline (named by source.json) plus the scenario overlay."""

import json
from pathlib import Path

from sentinel.models import CallEvent, TicketEvent


def data_files(data_dir: Path, name: str) -> list[Path]:
    data_dir = Path(data_dir)
    source = data_dir / "source.json"
    folders = [data_dir]
    if source.exists():
        folders.insert(0, Path(json.loads(source.read_text(encoding="utf-8"))["base"]))
    return [folder / name for folder in folders if (folder / name).exists()]


def read_rows(data_dir: Path, name: str) -> list[dict]:
    rows: list[dict] = []
    for path in data_files(data_dir, name):
        with path.open(encoding="utf-8") as handle:
            rows += [json.loads(line) for line in handle if line.strip()]
    return rows


def load_events(data_dir: Path) -> tuple[list[TicketEvent], list[CallEvent]]:
    tickets = [TicketEvent.model_validate(row) for row in read_rows(data_dir, "tickets.jsonl")]
    calls = [CallEvent.model_validate(row) for row in read_rows(data_dir, "calls.jsonl")]
    return tickets, calls
