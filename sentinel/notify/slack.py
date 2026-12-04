"""Slack war room. Best effort: a Slack problem is recorded and never stops the workflow.

Bot token + channel: one thread per case (chat.postMessage). Webhook only: flat messages.
"""

import json
from pathlib import Path

import httpx

from sentinel.agents import label

API = "https://slack.com/api/chat.postMessage"
EMOJI = {"detector": ":chart_with_upwards_trend:", "network": ":satellite_antenna:",
         "change": ":wrench:", "vendor": ":cloud:", "skeptic": ":thinking_face:",
         "application": ":computer:", "server": ":file_cabinet:",
         "commander": ":male-firefighter:", "comms": ":loudspeaker:", "executor": ":gear:",
         "scribe": ":memo:"}
MAX_FAILURES = 3


class SlackNotifier:
    def __init__(self, state_file: Path, bot_token: str | None = None, channel: str | None = None,
                 webhook_url: str | None = None, http: httpx.Client | None = None):
        self.state_file = Path(state_file)
        self._token, self._channel, self._webhook = bot_token, channel, webhook_url
        self.http = http or httpx.Client(timeout=4.0)
        self.errors: list[str] = []
        self._failures = 0

    @property
    def enabled(self) -> bool:
        return bool((self._token and self._channel) or self._webhook) and self._failures < MAX_FAILURES

    def _threads(self) -> dict:
        if self.state_file.exists():
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        return {}

    def _send(self, payload: dict) -> dict | None:
        try:
            if self._token:
                response = self.http.post(API, json={"channel": self._channel, **payload},
                                          headers={"Authorization": f"Bearer {self._token}"})
            else:
                response = self.http.post(self._webhook, json=payload)
            response.raise_for_status()
            body = response.json() if "json" in response.headers.get("content-type", "") else {}
            if self._token and not body.get("ok"):
                raise RuntimeError(f"Slack error: {body.get('error', 'unknown')}")
            self._failures = 0
            return body
        except Exception as error:  # never let Slack break an incident
            self._failures += 1
            message = f"{type(error).__name__}: {error}"
            for secret in filter(None, (self._token, self._webhook)):
                message = message.replace(secret, "[hidden]")
            self.errors.append(message[:300])
            return None

    def _thread(self, case_id: str, title: str) -> str | None:
        if not self._token:
            return None
        threads = self._threads()
        if case_id not in threads:
            body = self._send({"text": f":rotating_light: *{title}*: Sentinel agent war room "
                                       f"({case_id}). AI-generated; humans decide."})
            if not body or "ts" not in body:
                return None
            threads[case_id] = body["ts"]
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(json.dumps(threads), encoding="utf-8")
        return threads[case_id]

    def post_war_room(self, case_id: str, title: str, agent: str, text: str) -> None:
        if not self.enabled:
            return
        thread = self._thread(case_id, title)
        message = f"{EMOJI.get(agent, ':robot_face:')} *{label(agent)}*: {text}"
        if self._token and thread is None:
            return
        self._send({"text": message, **({"thread_ts": thread} if thread else {})})

    def send_approval(self, case_id: str, subject: str, summary: str, links: dict[str, str],
                      title: str = "") -> None:
        if not self.enabled:
            return
        thread = self._thread(case_id, title or subject)
        buttons = [{"type": "button", "text": {"type": "plain_text", "text": name.title()},
                    "url": url, **({"style": "primary"} if name == "approve" else {})}
                   for name, url in links.items()]
        blocks = [{"type": "section", "text": {"type": "mrkdwn",
                                               "text": f"*{subject}*\n{summary}"[:2900]}}]
        if buttons:
            blocks.append({"type": "actions", "elements": buttons})
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text":
                       "Buttons open the confirmation page. Nothing happens until you confirm."}]})
        self._send({"text": subject, "blocks": blocks, **({"thread_ts": thread} if thread else {})})

    def send_email(self, to: str, subject: str, body_html: str) -> None:
        return None

    def post_teams(self, channel: str, card: dict) -> None:
        return None


class Notifiers:
    """Send every message through each notifier."""

    def __init__(self, *notifiers):
        self.notifiers = notifiers

    def __getattr__(self, name):
        def fan_out(*args, **kwargs):
            for notifier in self.notifiers:
                method = getattr(notifier, name, None)
                if method:
                    method(*args, **kwargs)
        return fan_out
