"""Create or replace the Modal secret `sitescout` from a .env file: `make modal-secret` (ask first).

Only the names in SECRET_NAMES go in, and only when set. The values pass through a private temporary file, which
is deleted when the command finishes, and are never printed or put on a command line. The model and thinking
level aren't secret; deploy/modal_app.py sets them. SUPABASE_POOLER_URL, the publishable key and the JWKS URL
aren't needed: the backend reaches Supabase only through its REST API with the secret key.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

SECRET_NAME = "sitescout"
REQUIRED = ("ANTHROPIC_API_KEY", "LOGFIRE_TOKEN", "SUPABASE_URL", "SUPABASE_SECRET_KEY", "IP_HASH_SECRET")
OPTIONAL = ("DAILY_SPEND_CAP_USD",)
SECRET_NAMES = REQUIRED + OPTIONAL


def secret_values(dotenv: str) -> dict[str, str]:
    """The secret's values from .env text: SECRET_NAMES with a value, quotes removed. Raises if one is missing."""
    values = {}
    for line in dotenv.splitlines():
        name, sep, value = line.partition("=")
        name, value = name.strip().removeprefix("export "), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if sep and name in SECRET_NAMES and value:
            values[name] = value
    missing = [n for n in REQUIRED if n not in values]
    if missing:
        raise SystemExit(f"Set {', '.join(missing)} in .env first.")
    return values


def main() -> None:
    values = secret_values(Path(sys.argv[1]).read_text())
    print(f"secret {SECRET_NAME}: {' '.join(values)}")
    # Modal's --from-dotenv needs python-dotenv; --from-json needs nothing extra
    with tempfile.NamedTemporaryFile("w", suffix=".json") as f:  # created readable by this user only
        json.dump(values, f)
        f.flush()
        subprocess.run(["modal", "secret", "create", "--force", SECRET_NAME, "--from-json", f.name], check=True)


if __name__ == "__main__":
    main()
