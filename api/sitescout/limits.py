"""Spend control for live questions (SPEC.md, Deployment and Spend Control).

Before a run, Limits.admit checks, in order:
- the access key, if the request sends X-Access-Key: malformed, unknown or expired gets 401;
- the daily spend cap for the caller's pool: visitors without a key share one cap, key holders another, each
  DAILY_SPEND_CAP_USD per UTC day. A reached cap gets 503 daily_cap_reached;
- the hourly limit: PER_IP_PER_HOUR live questions per IP without a key, ACCESS_KEY_PER_HOUR per key. Over it gets
  429 with Retry-After.
After a run, Limits.record logs it to scout_runs, which those checks count and sum.

Only hashes leave this module. The IP is an HMAC under IP_HASH_SECRET (an IPv6 address by its /64, which one
household holds); the key is a SHA-256 of the token. Raw values never reach the database, a span or a log.
Supabase is reached through its REST API with the secret key on the apikey header (SPEC.md, Tech Stack: httpx).
"""

import asyncio
import hashlib
import hmac
import ipaddress
import math
import os
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

import httpx
import logfire
from fastapi import Request

from sitescout.thresholds import (
    ACCESS_KEY_PER_HOUR,
    DEFAULT_DAILY_SPEND_CAP_USD,
    MAX_COST_USD,
    PER_IP_PER_HOUR,
)

KEY_PREFIX = "ssk_"
KEY_PATTERN = re.compile(r"ssk_[A-Za-z0-9_-]{43}")  # the prefix and 32 random bytes, base64url
KEY_HEADER = "x-access-key"
HOUR = timedelta(hours=1)

RunStatus = Literal["ok", "budget_exceeded", "validator_failed", "provider_error"]
LimitErrorCode = Literal["invalid_access_key", "rate_limited", "daily_cap_reached", "limits_unavailable"]


# ---------------------------------------------------------------- pure helpers


def new_key() -> str:
    """A new access key: shown once to the owner, stored only as its hash."""
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def network_of(ip: str) -> str:
    """The address a limit counts: an IPv4 address as is, an IPv6 address as its /64."""
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.IPv6Network(f"{addr}/64", strict=False))
    return str(addr)


def hash_ip(ip: str, secret: str) -> str:
    return hmac.new(secret.encode(), network_of(ip).encode(), hashlib.sha256).hexdigest()


def utc_day_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def seconds_until(moment: datetime, now: datetime) -> int:
    """Whole seconds from now to moment, at least 1: a Retry-After value."""
    return max(1, math.ceil((moment - now).total_seconds()))


def hour_retry_after(recent: list[datetime], per_hour: int, now: datetime) -> int | None:
    """None when another run fits in the hour; else seconds until one does.

    recent holds the caller's runs in the last hour, newest first, at most per_hour of them. A run fits again
    once the per_hour-th newest is an hour old.
    """
    if len(recent) < per_hour:
        return None
    return seconds_until(recent[per_hour - 1] + HOUR, now)


def recorded_cost(cost_usd: float | None, status: RunStatus) -> float:
    """The cost a run adds to the daily cap.

    A finished run whose model has no published price counts as the per-query cap, so the daily cap still holds.
    A provider or validator failure carries no usage, so it counts as 0: the day's total can be low by at most
    the per-query cap for each such run.
    """
    if cost_usd is not None:
        return cost_usd
    return MAX_COST_USD if status in ("ok", "budget_exceeded") else 0.0


# ---------------------------------------------------------------- the usage store


@dataclass(frozen=True)
class AccessKey:
    id: str
    expires_at: datetime | None


@dataclass(frozen=True)
class RunRecord:
    ip_hash: str
    key_id: str | None
    question: str
    model: str
    cost_usd: float
    latency_ms: int
    status: RunStatus
    trace_id: str | None


class UsageUnavailable(Exception):
    """The usage store couldn't be reached or answered with an error."""


class UsageStore(Protocol):
    async def find_key(self, key_hash: str) -> AccessKey | None: ...

    async def recent_runs(self, since: datetime, ip_hash: str, key_id: str | None, limit: int) -> list[datetime]:
        """created_at of the newest runs after a time, newest first: with that key, or from that IP without one."""
        ...

    async def spent_since(self, since: datetime, keyed: bool) -> float: ...

    async def record(self, run: RunRecord) -> None: ...


class SupabaseUsage:
    """scout_runs and access_keys through Supabase's REST API (the migration in supabase/migrations/)."""

    def __init__(self, url: str, secret_key: str, client: httpx.AsyncClient | None = None) -> None:
        # Secret keys go on the apikey header only; as a Bearer token Supabase rejects them as an invalid JWT
        self._client = client or httpx.AsyncClient(timeout=5.0)
        self._base = url.rstrip("/") + "/rest/v1"
        self._headers = {"apikey": secret_key}

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = {**self._headers, **kwargs.pop("headers", {})}
        try:
            response = await self._client.request(method, self._base + path, headers=headers, **kwargs)
            response.raise_for_status()
        except httpx.HTTPError as e:
            # The status alone: a response body or URL could carry a hash, and httpx errors repeat the URL
            status = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else None
            raise UsageUnavailable(
                f"Supabase {method} {path.split('?')[0]} failed ({status or type(e).__name__})"
            ) from None
        return response

    async def find_key(self, key_hash: str) -> AccessKey | None:
        rows = (
            await self._request("GET", "/access_keys", params={"select": "id,expires_at", "key_hash": f"eq.{key_hash}"})
        ).json()
        if not rows:
            return None
        expires = rows[0]["expires_at"]
        return AccessKey(id=rows[0]["id"], expires_at=datetime.fromisoformat(expires) if expires else None)

    async def recent_runs(self, since: datetime, ip_hash: str, key_id: str | None, limit: int) -> list[datetime]:
        params = {
            "select": "created_at",
            "created_at": f"gt.{since.isoformat()}",  # an hour-old run has left the window
            "order": "created_at.desc",
            "limit": str(limit),
        }
        if key_id is None:
            params |= {"ip_hash": f"eq.{ip_hash}", "key_id": "is.null"}
        else:
            params |= {"key_id": f"eq.{key_id}"}
        rows = (await self._request("GET", "/scout_runs", params=params)).json()
        return [datetime.fromisoformat(r["created_at"]) for r in rows]

    async def spent_since(self, since: datetime, keyed: bool) -> float:
        response = await self._request(
            "POST", "/rpc/scout_spent_since", json={"since": since.isoformat(), "keyed": keyed}
        )
        return float(response.json())

    async def record(self, run: RunRecord) -> None:
        await self._request(
            "POST",
            "/scout_runs",
            json={k: v for k, v in run.__dict__.items()},
            headers={"Prefer": "return=minimal"},
        )

    async def add_key(self, key_hash: str, label: str, expires_at: datetime | None) -> str:
        """Store a new key's hash; returns its id. Used by scripts/new_access_key.py, never by the API."""
        body = {"key_hash": key_hash, "label": label, "expires_at": expires_at.isoformat() if expires_at else None}
        response = await self._request("POST", "/access_keys", json=body, headers={"Prefer": "return=representation"})
        return response.json()[0]["id"]


# ---------------------------------------------------------------- the checks


class LimitError(Exception):
    """A live question refused before it runs; the API answers with status and, for 429 and 503, Retry-After."""

    def __init__(self, status: int, error: LimitErrorCode, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.error = error
        self.message = message
        self.retry_after = retry_after


@dataclass(frozen=True)
class Admission:
    """Who a live question counts against: an IP hash, and the key's id when one was sent."""

    ip_hash: str
    key_id: str | None


def utc_now() -> datetime:
    return datetime.now(UTC)


class Limits:
    def __init__(
        self,
        store: UsageStore,
        ip_secret: str,
        daily_cap_usd: float = DEFAULT_DAILY_SPEND_CAP_USD,
        per_ip_per_hour: int = PER_IP_PER_HOUR,
        per_key_per_hour: int = ACCESS_KEY_PER_HOUR,
        forwarded_hops: int = 0,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.store = store
        self._ip_secret = ip_secret
        self.daily_cap_usd = daily_cap_usd
        self.per_ip_per_hour = per_ip_per_hour
        self.per_key_per_hour = per_key_per_hour
        # Proxies in front of the app that append to X-Forwarded-For; 0 trusts the socket's address instead
        self.forwarded_hops = forwarded_hops
        self.clock = clock

    def client_ip(self, request: Request) -> str:
        """The caller's address. Behind n trusted proxies it's the nth X-Forwarded-For entry from the right:
        entries further left come from the caller and can be forged."""
        if self.forwarded_hops:
            hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
            if len(hops) >= self.forwarded_hops:
                return hops[-self.forwarded_hops]
        return request.client.host if request.client else "0.0.0.0"

    async def admit(self, request: Request) -> Admission:
        """Let a live question run, or raise LimitError."""
        try:
            return await self._admit(request)
        except UsageUnavailable as e:
            logfire.error("usage store unavailable", reason=str(e))
            raise LimitError(
                503, "limits_unavailable", "Live questions are paused for a moment. The examples still work."
            ) from None

    async def _admit(self, request: Request) -> Admission:
        now = self.clock()
        key_id = None
        token = request.headers.get(KEY_HEADER)
        if token is not None:
            if not KEY_PATTERN.fullmatch(token):
                raise LimitError(401, "invalid_access_key", "That access key isn't in the right format.")
            key = await self.store.find_key(hash_key(token))
            if key is None or (key.expires_at is not None and key.expires_at <= now):
                raise LimitError(401, "invalid_access_key", "That access key is unknown or has expired.")
            key_id = key.id
        ip_hash = hash_ip(self.client_ip(request), self._ip_secret)
        per_hour = self.per_key_per_hour if key_id else self.per_ip_per_hour

        recent, spent = await asyncio.gather(
            self.store.recent_runs(now - HOUR, ip_hash, key_id, per_hour),
            self.store.spent_since(utc_day_start(now), keyed=key_id is not None),
        )
        if spent >= self.daily_cap_usd:
            raise LimitError(
                503,
                "daily_cap_reached",
                "Today's budget for live questions is spent. The examples still work, and live questions resume "
                "at midnight UTC.",
                retry_after=seconds_until(utc_day_start(now) + timedelta(days=1), now),
            )
        wait = hour_retry_after(recent, per_hour, now)
        if wait is not None:
            who = "with this access key" if key_id else "from one address without an access key"
            raise LimitError(429, "rate_limited", f"That's {per_hour} live questions this hour {who}.", wait)
        return Admission(ip_hash=ip_hash, key_id=key_id)

    async def record(self, admission: Admission, question: str, model: str, cost_usd: float | None,
                     latency_ms: int, status: RunStatus, trace_id: str | None) -> None:  # fmt: skip
        """Log a run to scout_runs. A failure is traced, not raised: the caller already has the answer."""
        run = RunRecord(
            ip_hash=admission.ip_hash,
            key_id=admission.key_id,
            question=question,
            model=model,
            cost_usd=round(recorded_cost(cost_usd, status), 6),
            latency_ms=latency_ms,
            status=status,
            trace_id=trace_id,
        )
        try:
            await self.store.record(run)
        except UsageUnavailable as e:
            logfire.error("usage record failed; this run's spend is not counted", reason=str(e), status=status)


def limits_from_env(required: bool) -> Limits | None:
    """Limits over Supabase from SUPABASE_URL, SUPABASE_SECRET_KEY, IP_HASH_SECRET and DAILY_SPEND_CAP_USD.

    Missing settings raise when required (the deployed app), else return None (make dev without Supabase).
    """
    names = ("SUPABASE_URL", "SUPABASE_SECRET_KEY", "IP_HASH_SECRET")
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        if required:
            raise RuntimeError(
                f"Spend control needs {', '.join(missing)}; the app won't serve live questions without it."
            )
        logfire.warn("spend control is off: {missing} not set", missing=", ".join(missing))
        return None
    cap = float(os.environ.get("DAILY_SPEND_CAP_USD") or DEFAULT_DAILY_SPEND_CAP_USD)
    store = SupabaseUsage(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SECRET_KEY"])
    return Limits(store, ip_secret=os.environ["IP_HASH_SECRET"], daily_cap_usd=cap)
