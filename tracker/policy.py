import yaml
from pathlib import Path

POLICY_PATH = Path(__file__).parent / "soar_policy.yaml"

DEFAULT_POLICY = """# SOAR Autonomous Guardrail Policy
version: "1.0.0"

# Guardrail limits
max_retries: 3
cooldown_seconds: 60
auto_revert_on_failure: true
require_soak_test: true
soak_duration_seconds: 30

# Endpoints where auto-patching and auto-revert are disabled (protected)
protected_endpoints:
  - "/payments/charge"

# Allowed exception types for auto-remediation
allowed_exceptions:
  - "TypeError"
  - "KeyError"
  - "ValueError"
  - "ZeroDivisionError"

# Prohibited actions
prohibited_actions:
  - "rm -rf"
  - "drop database"
  - "git push --force"
"""

def load_policy() -> dict:
    if POLICY_PATH.exists():
        with open(POLICY_PATH, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)
    return yaml.safe_load(DEFAULT_POLICY)

def is_endpoint_protected(endpoint: str) -> bool:
    policy = load_policy()
    protected = policy.get("protected_endpoints", [])
    return endpoint in protected

def is_exception_allowed(exception_type: str) -> bool:
    policy = load_policy()
    allowed = policy.get("allowed_exceptions", [])
    return exception_type in allowed
