"""Create or replace the Modal secret `sitescout` from a .env file: `make modal-secret` (ask first).

Only the names in SECRET_NAMES go in, and only when set. The values pass through a private temporary file, which
is deleted when the command finishes, and are never printed or put on a command line. The model and thinking
level aren't secret; deploy/modal_app.py sets them. SUPABASE_POOLER_URL, the publishable key and the JWKS URL
aren't needed: the backend reaches Supabase only through its REST API with the secret key.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

SECRET_NAME = "sitescout"
REQUIRED = ("ANTHROPIC_API_KEY", "LOGFIRE_TOKEN", "SUPABASE_URL", "SUPABASE_SECRET_KEY", "IP_HASH_SECRET")
OPTIONAL = ("DAILY_SPEND_CAP_USD",)
SECRET_NAMES = REQUIRED + OPTIONAL


def secret_lines(dotenv: str) -> list[str]:
    """The .env lines that go in the secret: SECRET_NAMES with a value, in file order. Raises if one is missing."""
    lines = [
        line
        for line in dotenv.splitlines()
        if "=" in line and line.split("=", 1)[0].strip() in SECRET_NAMES and line.split("=", 1)[1].strip()
    ]
    present = {line.split("=", 1)[0].strip() for line in lines}
    missing = [n for n in REQUIRED if n not in present]
    if missing:
        raise SystemExit(f"Set {', '.join(missing)} in .env first.")
    return lines


def main() -> None:
    lines = secret_lines(Path(sys.argv[1]).read_text())
    print(f"secret {SECRET_NAME}: {' '.join(line.split('=', 1)[0].strip() for line in lines)}")
    with tempfile.NamedTemporaryFile("w", suffix=".env") as f:  # created readable by this user only
        f.write("\n".join(lines) + "\n")
        f.flush()
        subprocess.run(["modal", "secret", "create", "--force", SECRET_NAME, "--from-dotenv", f.name], check=True)


if __name__ == "__main__":
    main()
