"""Logfire setup (SPEC.md, Observability).

configure() is called once at startup by the API and by scripts. Spans go to Logfire only when LOGFIRE_TOKEN is
set; with console=True they also print locally, which is how to see a run's trace without an account.
Logfire's default scrubbing stays on, and nothing here logs a provider key.
"""

import logfire


def instrument() -> None:
    """Trace every agent run, model request and tool call (the HTTP span is added by the API in Task 19)."""
    logfire.instrument_pydantic_ai()


def configure(console: bool = False) -> None:
    logfire.configure(
        service_name="sitescout",
        send_to_logfire="if-token-present",
        console=None if console else False,
    )
    instrument()
