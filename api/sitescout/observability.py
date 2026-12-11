"""Logfire setup (SPEC.md, Observability).

configure() is called once at startup by the API and by scripts. Spans go to Logfire only when a write token is
present: LOGFIRE_TOKEN, or the project credential `logfire-cli init` saved in .logfire/ at the repo root. With
console=True they also print locally, which is how to see a run's trace without an account.
Logfire's default scrubbing stays on, with the caller's IP and access keys added, and nothing here logs a provider key.
"""

import os
from pathlib import Path

import logfire

SERVICE_NAME = "sitescout"

# `logfire-cli init` writes the credential at the repo root, but commands run from api/, where the SDK's default
# `.logfire` lookup would miss it. LOGFIRE_CREDENTIALS_DIR, when set, wins.
REPO_CREDENTIALS_DIR = Path(__file__).resolve().parents[2] / ".logfire"


def credentials_dir() -> Path:
    return Path(os.environ.get("LOGFIRE_CREDENTIALS_DIR") or REPO_CREDENTIALS_DIR)


def instrument() -> None:
    """Trace every agent run, model request and tool call (the HTTP span is added by the API in Task 19)."""
    logfire.instrument_pydantic_ai()


# Attribute names scrubbed on top of Logfire's defaults: the HTTP span records the caller's address as
# net.peer.ip (and, behind a proxy, client.address or X-Forwarded-For), and no access key may reach a span
SCRUB_PATTERNS = [r"peer\.ip", r"client[._ -]?(?:ip|address)", r"forwarded[._ -]?for", r"access[._ -]?key"]


def scrubbing() -> logfire.ScrubbingOptions:
    return logfire.ScrubbingOptions(extra_patterns=SCRUB_PATTERNS)


def configure(console: bool = False) -> None:
    logfire.configure(
        service_name=SERVICE_NAME,
        send_to_logfire="if-token-present",
        console=None if console else False,
        data_dir=credentials_dir(),
        scrubbing=scrubbing(),
    )
    instrument()
