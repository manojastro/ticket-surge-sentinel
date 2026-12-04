"""Demo notifier: each message becomes a file under the outbox folder."""

import json
from pathlib import Path


class MockOutbox:
    def __init__(self, folder: Path, clock):
        self.folder = Path(folder)
        self.clock = clock
        self.folder.mkdir(parents=True, exist_ok=True)

    def _write(self, kind: str, message: dict) -> Path:
        number = len(list(self.folder.glob("msg-*.json"))) + 1
        path = self.folder / f"msg-{number:04d}-{kind}.json"
        record = {"sent_at": self.clock.now().isoformat(), "type": kind, **message}
        path.write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")
        return path

    def send_email(self, to: str, subject: str, body_html: str) -> None:
        path = self._write("email", {"to": to, "subject": subject, "body_html": body_html})
        path.with_suffix(".html").write_text(
            f"<meta charset='utf-8'><title>mock email</title>{body_html}", encoding="utf-8")
        print(f"[outbox] email to {to}: {subject}")

    def post_teams(self, channel: str, card: dict) -> None:
        self._write("teams", {"channel": channel, "card": card})
        print(f"[outbox] teams {channel}: {card.get('title', '')}")

    def post_war_room(self, case_id: str, title: str, agent: str, text: str) -> None:
        self._write("war_room", {"case_id": case_id, "title": title, "agent": agent, "text": text})
        print(f"[war room] {agent}: {text[:100]}")

    def send_approval(self, *args, **kwargs) -> None:
        return None  # the email copy is already in the outbox
