#!/usr/bin/env python3
"""One-time .env generator for key_gateway.

Generates cryptographically random secrets and writes .env WITHOUT printing
any secret values to stdout. Safe to run once; will not clobber an existing .env.
"""
import secrets
import sys
from pathlib import Path

GATEWAY_DIR = Path(__file__).parent
ENV_PATH = GATEWAY_DIR / ".env"

TEMPLATE = """\
# key_gateway environment configuration (generated {generated_at})
# NEVER commit this file to git.

LLM_API_KEY=sk-ant-PASTE_YOUR_REAL_KEY_HERE
LLM_MODEL=claude-sonnet-4-5

SIGNING_SECRET={signing_secret}
BROKER_ADMIN_TOKEN={broker_admin_token}
N8N_ENCRYPTION_KEY={n8n_encryption_key}

SCOPED_KEY_TTL_SECONDS=300
SCOPED_KEY_MAX_CALLS=10

GATEWAY_HOST=0.0.0.0
GATEWAY_PORT=8003
"""


def main() -> int:
    if ENV_PATH.exists():
        alt = GATEWAY_DIR / ".env.generated"
        alt.write_text(
            TEMPLATE.format(
                generated_at="MANUAL RUN",
                signing_secret=secrets.token_hex(32),
                broker_admin_token=secrets.token_hex(32),
                n8n_encryption_key=secrets.token_hex(32),
            ),
            encoding="utf-8",
        )
        print(f"[!] .env already exists - NOT overwritten.")
        print(f"[!] Fresh secrets written to {alt} instead.")
        print("[!] Delete .env.generated after merging values manually.")
        return 1

    ENV_PATH.write_text(
        TEMPLATE.format(
            generated_at="2026-12-05",
            signing_secret=secrets.token_hex(32),
            broker_admin_token=secrets.token_hex(32),
            n8n_encryption_key=secrets.token_hex(32),
        ),
        encoding="utf-8",
    )

    # Restrict permissions to owner-only on POSIX; skip cleanly on Windows.
    if sys.platform != "win32":
        import os
        os.chmod(ENV_PATH, 0o600)
        print("[i] .env permissions set to 600 (owner read/write only).")
    else:
        print("[i] Windows detected - skipping chmod 600 (NTFS ACLs apply).")

    print(f"[+] Wrote {ENV_PATH} with fresh random SIGNING_SECRET, "
          f"BROKER_ADMIN_TOKEN, N8N_ENCRYPTION_KEY (values not printed).")
    print("[i] LLM_API_KEY is a placeholder - paste your real key manually.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
