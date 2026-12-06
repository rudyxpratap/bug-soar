import yaml
from pathlib import Path

POLICY_PATH = Path(__file__).parent.parent / "soar_policy.yaml"

DEFAULT_POLICY = {
    "allowed_playbooks": ["NULL_GUARD", "TYPE_DRIFT"],
    "max_files_changed": 2,
    "max_diff_lines": 25,
    "require_regression_test": True,
    "protected_paths": ["payments/**", "auth/**", "config/**", "soar_policy.yaml"],
    "cooldown_seconds": 60,
    "soak_seconds": 5,
    "auto_revert_on_failed_verify": True
}

def load_policy() -> dict:
    if POLICY_PATH.exists():
        with open(POLICY_PATH, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)
    return DEFAULT_POLICY

def is_path_protected(relative_path: str) -> bool:
    """Check if relative path matches any protected path pattern."""
    import fnmatch
    policy = load_policy()
    protected = policy.get("protected_paths", [])

    # Path traversal check
    if ".." in relative_path or relative_path.startswith("/"):
        return True

    clean_path = relative_path.replace("\\", "/").lstrip("./")
    for pattern in protected:
        if fnmatch.fnmatch(clean_path, pattern):
            return True
        # Also check directory prefix like payments/
        if pattern.endswith("/**"):
            dir_prefix = pattern[:-3]
            if clean_path.startswith(dir_prefix):
                return True

    return False

def check_diff_lines_limit(diff_text: str) -> tuple[bool, int]:
    """Check if diff line count exceeds policy limit."""
    policy = load_policy()
    max_lines = policy.get("max_diff_lines", 25)
    added_deleted_lines = len([line for line in diff_text.splitlines()
                              if line.startswith("+") or line.startswith("-")])
    return added_deleted_lines <= max_lines, added_deleted_lines
