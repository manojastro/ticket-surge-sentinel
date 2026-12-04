"""Environment settings. Only mock data sources are built; Bedrock is an opt-in assessor."""

import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = "anthropic.claude-opus-5-5"


class PolicyError(ValueError):
    """Configuration or policy is invalid; the app must not start."""


@dataclass(frozen=True)
class Settings:
    mode: str
    llm: str
    base_url: str
    approval_secret: str = field(repr=False)
    anthropic_model: str
    aws_region: str | None
    aws_profile: str | None
    data_dir: Path
    db_path: Path
    audit_path: Path
    outbox_dir: Path
    slack_bot_token: str | None = field(default=None, repr=False)
    slack_channel: str | None = None
    slack_webhook_url: str | None = field(default=None, repr=False)
    bedrock_api_key: str | None = field(default=None, repr=False)


def _read_dotenv(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split(" #")[0].strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def _local_secret(path: Path) -> str:
    """A random signing secret for this installation, kept beside the database (gitignored)."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_urlsafe(32), encoding="ascii")
    return path.read_text(encoding="ascii").strip()


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    if env is None:
        env = {**_read_dotenv(ROOT / ".env"), **os.environ}

    def get(key: str, default: str) -> str:
        return env.get(key) or default

    def path(key: str, default: str) -> Path:
        value = Path(get(key, default))
        return value if value.is_absolute() else ROOT / value

    mode = get("SENTINEL_MODE", "mock")
    llm = get("SENTINEL_LLM", "rules")
    region = env.get("AWS_REGION") or None
    if mode != "mock":
        raise PolicyError("Only SENTINEL_MODE=mock is built; live adapters are not implemented.")
    if llm not in ("rules", "bedrock"):
        raise PolicyError("SENTINEL_LLM must be 'rules' or 'bedrock'.")
    if llm == "bedrock" and not region:
        raise PolicyError("SENTINEL_LLM=bedrock needs AWS_REGION.")
    slack_token = env.get("SLACK_BOT_TOKEN") or None
    slack_channel = env.get("SLACK_CHANNEL_ID") or None
    if slack_token and not slack_channel:
        raise PolicyError("SLACK_BOT_TOKEN needs SLACK_CHANNEL_ID.")
    db_path = path("DB_PATH", "data/sentinel.db")
    secret = env.get("APPROVAL_SECRET") or ""
    if secret in ("", "change-me"):  # never sign with a published default
        secret = _local_secret(db_path.parent / "approval.secret")
    return Settings(
        mode=mode,
        llm=llm,
        base_url=get("BASE_URL", "http://localhost:8000"),
        approval_secret=secret,
        anthropic_model=get("ANTHROPIC_MODEL", DEFAULT_MODEL),
        aws_region=region,
        aws_profile=env.get("AWS_PROFILE") or None,
        data_dir=path("DATA_DIR", "data/mock/runtime"),
        db_path=db_path,
        audit_path=path("AUDIT_PATH", "data/audit.jsonl"),
        outbox_dir=path("OUTBOX_DIR", "outbox"),
        slack_bot_token=slack_token,
        slack_channel=slack_channel,
        slack_webhook_url=env.get("SLACK_WEBHOOK_URL") or None,
        bedrock_api_key=env.get("AWS_BEARER_TOKEN_BEDROCK") or None,
    )
