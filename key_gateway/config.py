"""key_gateway configuration: .env loading, startup validation, log secret masking."""
import logging
import os
import re
import sys

from dotenv import load_dotenv

GATEWAY_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(GATEWAY_DIR, ".env"))

# Accept multiple env var names for the master NIM key
LLM_API_KEY = (
    os.environ.get("LLM_API_KEY")
    or os.environ.get("NVIDIA_API_KEY")
    or os.environ.get("NIM_API_KEY")
)
LLM_MODEL = os.environ.get("LLM_MODEL", "mistralai/mistral-large-4-1t-a52b")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://integrate.api.nvidia.com/v1")
GATEWAY_HOST = os.environ.get("GATEWAY_HOST", "127.0.0.1")
GATEWAY_PORT = int(os.environ.get("GATEWAY_PORT", "8003"))
BROKER_ADMIN_TOKEN = os.environ.get("BROKER_ADMIN_TOKEN")

REQUIRED_VARS = ("LLM_API_KEY", "LLM_MODEL", "SIGNING_SECRET", "BROKER_ADMIN_TOKEN", "N8N_ENCRYPTION_KEY")
MIN_LENGTHS = {"SIGNING_SECRET": 32, "BROKER_ADMIN_TOKEN": 32}
PLACEHOLDER_MARKERS = ("PASTE_YOUR", "replace-with")


class ConfigError(SystemExit):
    def __init__(self, message: str):
        print(f"[config] FATAL: {message}", file=sys.stderr)
        super().__init__(1)


def validate_env() -> None:
    """Fail fast (exit 1) if required vars are missing, too short, or placeholders.

    Never prints secret values - only variable names and failure reasons.
    """
    missing: list[str] = []
    too_short: list[str] = []
    placeholders: list[str] = []

    for var in REQUIRED_VARS:
        value = os.environ.get(var)
        if not value:
            missing.append(var)
            continue
        if any(marker in value for marker in PLACEHOLDER_MARKERS):
            placeholders.append(var)
            continue
        min_len = MIN_LENGTHS.get(var)
        if min_len is not None and len(value) < min_len:
            too_short.append(f"{var} (min {min_len} chars)")

    problems = []
    if missing:
        problems.append(f"missing: {', '.join(missing)}")
    if placeholders:
        problems.append(f"still set to placeholder values: {', '.join(placeholders)}")
    if too_short:
        problems.append(f"too short: {'; '.join(too_short)}")

    if problems:
        raise ConfigError(
            "Invalid environment configuration -> " + " | ".join(problems)
            + ". See key_gateway/.env.example for required variables."
        )


# --- Log masking -------------------------------------------------------------

_SECRET_PATTERNS = [
    re.compile(r"sk-ant-\S+"),
    re.compile(r"sk_scoped_[A-Za-z0-9._-]+"),
    re.compile(r"nvapi-\S+", re.IGNORECASE),
    re.compile(r"Bearer\s+\S+", re.IGNORECASE),
]

_REDACTED = "[REDACTED_SECRET]"


def mask_secrets(text: str) -> str:
    """Redact known secret token formats from arbitrary text."""
    if not isinstance(text, str):
        text = str(text)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(_REDACTED, text)
    # Runtime values of secret env vars (exact-match redaction)
    for var in ("LLM_API_KEY", "SIGNING_SECRET", "BROKER_ADMIN_TOKEN"):
        value = os.environ.get(var)
        if value:
            text = text.replace(value, _REDACTED)
    return text


class SecretMaskingFilter(logging.Filter):
    """Logging filter that redacts secrets from every emitted record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask_secrets(record.getMessage())
        record.args = ()
        return True


def configure_logging() -> logging.Logger:
    logger = logging.getLogger("key_gateway")
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(SecretMaskingFilter())
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger
