"""limits.py and its wiring into /scout: hourly limits, access keys, the daily cap and the usage log.

The API tests run over an in-memory usage store and a fixed clock; the Supabase client is tested against
httpx's MockTransport. Nothing here needs a network or a key.
"""

import json
from datetime import UTC, datetime, timedelta

import httpx
import logfire
import pytest
from fastapi.testclient import TestClient
from logfire.testing import TestExporter
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel

from sitescout.api import create_app
from sitescout.limits import (
    KEY_PATTERN,
    AccessKey,
    Limits,
    RunRecord,
    SupabaseUsage,
    UsageUnavailable,
    hash_ip,
    hash_key,
    hour_retry_after,
    limits_from_env,
    network_of,
    new_key,
    recorded_cost,
    utc_day_start,
)
from sitescout.observability import scrubbing
from sitescout.store import Store
from sitescout.thresholds import ACCESS_KEY_PER_HOUR, MAX_COST_USD, PER_IP_PER_HOUR
from tests.fixtures.build_fixture_store import STORE_DIR
from tests.test_validator import scripted

pytestmark = pytest.mark.filterwarnings("ignore::pydantic_ai.usage.CostNotFoundWarning")

QUESTION = "Flat land in eastern Colorado"
IP = "203.0.113.9"
OTHER_IP = "198.51.100.7"
SECRET = "test-ip-secret"
NOON = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime = NOON) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class FakeUsage:
    """scout_runs and access_keys in memory, answering the queries SupabaseUsage sends."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.keys: dict[str, AccessKey] = {}
        self.runs: list[tuple[datetime, RunRecord]] = []
        self.down = False

    def _check(self) -> None:
        if self.down:
            raise UsageUnavailable("Supabase GET /scout_runs failed (503)")

    def add_key(self, token: str, expires_at: datetime | None = None) -> str:
        key_id = f"key-{len(self.keys) + 1}"
        self.keys[hash_key(token)] = AccessKey(id=key_id, expires_at=expires_at)
        return key_id

    async def find_key(self, key_hash: str) -> AccessKey | None:
        self._check()
        return self.keys.get(key_hash)

    async def recent_runs(self, since: datetime, ip_hash: str, key_id: str | None, limit: int) -> list[datetime]:
        self._check()
        mine = [
            t
            for t, r in self.runs
            if t > since and (r.key_id == key_id if key_id else (r.key_id is None and r.ip_hash == ip_hash))
        ]
        return sorted(mine, reverse=True)[:limit]

    async def spent_since(self, since: datetime, keyed: bool) -> float:
        self._check()
        return sum(r.cost_usd for t, r in self.runs if t >= since and (r.key_id is not None) == keyed)

    async def record(self, run: RunRecord) -> None:
        self._check()
        self.runs.append((self.clock(), run))

    def seed(self, n: int, cost_usd: float = 0.002, ip: str = IP, key_id: str | None = None) -> None:
        for _ in range(n):
            run = RunRecord(hash_ip(ip, SECRET), key_id, QUESTION, "seed", cost_usd, 1000, "ok", None)
            self.runs.append((self.clock(), run))


def setup(model: FunctionModel | None = None, cap: float = 3.0) -> tuple[FakeUsage, Clock, Limits, TestClient]:
    clock = Clock()
    usage = FakeUsage(clock)
    limits = Limits(usage, ip_secret=SECRET, daily_cap_usd=cap, clock=clock)
    app = create_app(store=Store(STORE_DIR), model=model or FunctionModel(scripted(bad_times=0)), limits=limits)
    return usage, clock, limits, TestClient(app, client=(IP, 50000))


def ask(client: TestClient, key: str | None = None, ip: str | None = None) -> httpx.Response:
    headers = {"X-Access-Key": key} if key else {}
    if ip is not None:
        client = TestClient(client.app, client=(ip, 50000))
    return client.post("/scout", json={"question": QUESTION}, headers=headers)


# ---------------------------------------------------------------- pure helpers


def test_ipv6_counts_by_its_64_and_ipv4_by_its_address() -> None:
    assert network_of("2001:db8:1:2::1") == network_of("2001:db8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert network_of("2001:db8:1:3::1") != network_of("2001:db8:1:2::1")
    assert network_of("::ffff:203.0.113.9") == network_of(IP) == IP


def test_an_ip_hash_is_keyed_and_hides_the_address() -> None:
    h = hash_ip(IP, SECRET)
    assert h == hash_ip(IP, SECRET) != hash_ip(IP, "another secret") != hash_ip(OTHER_IP, SECRET)
    assert IP not in h and len(h) == 64


def test_new_keys_match_the_key_format_and_differ() -> None:
    a, b = new_key(), new_key()
    assert KEY_PATTERN.fullmatch(a) and KEY_PATTERN.fullmatch(b) and a != b
    assert hash_key(a) == hash_key(a) != hash_key(b) and a not in hash_key(a)


def test_hour_retry_after_waits_for_the_limit_th_newest_run_to_age_out() -> None:
    recent = [NOON - timedelta(minutes=m) for m in (1, 10, 20, 30, 40)]  # newest first
    assert hour_retry_after(recent[:4], 5, NOON) is None
    assert hour_retry_after(recent, 5, NOON) == 20 * 60  # the run 40 minutes ago frees a slot in 20 minutes
    assert hour_retry_after([NOON - timedelta(minutes=59, seconds=59.5)], 1, NOON) == 1


def test_recorded_cost_counts_an_unknown_finished_run_at_the_per_query_cap() -> None:
    assert recorded_cost(0.0025, "ok") == 0.0025
    assert recorded_cost(None, "ok") == recorded_cost(None, "budget_exceeded") == MAX_COST_USD
    assert recorded_cost(None, "provider_error") == recorded_cost(None, "validator_failed") == 0.0


def test_the_day_starts_at_utc_midnight() -> None:
    late_denver = datetime(2026, 12, 11, 23, 30, tzinfo=UTC) - timedelta(hours=7)  # 16:30 UTC
    assert utc_day_start(late_denver) == datetime(2026, 12, 11, tzinfo=UTC)


# ---------------------------------------------------------------- hourly limits


def test_the_sixth_question_in_an_hour_from_one_ip_gets_429_with_retry_after() -> None:
    usage, clock, _, client = setup()
    for i in range(PER_IP_PER_HOUR):
        assert ask(client).status_code == 200, i
        clock.now += timedelta(minutes=5)
    r = ask(client)
    assert r.status_code == 429
    assert r.json()["error"] == "rate_limited"
    assert int(r.headers["retry-after"]) == 60 * 60 - 25 * 60  # the first run, 25 minutes ago, ages out
    assert len(usage.runs) == PER_IP_PER_HOUR  # the refused question wasn't run or logged

    assert ask(client, ip=OTHER_IP).status_code == 200  # another address has its own hour
    clock.now += timedelta(minutes=35)
    assert ask(client).status_code == 200  # and the first one is back once a run is an hour old


def test_a_valid_key_gets_through_after_the_ip_limit() -> None:
    usage, _, _, client = setup()
    token = new_key()
    key_id = usage.add_key(token)
    usage.seed(PER_IP_PER_HOUR)
    assert ask(client).status_code == 429
    r = ask(client, key=token)
    assert r.status_code == 200
    assert usage.runs[-1][1].key_id == key_id


def test_a_key_has_its_own_hourly_limit() -> None:
    usage, _, _, client = setup()
    token = new_key()
    usage.seed(ACCESS_KEY_PER_HOUR, key_id=usage.add_key(token))
    r = ask(client, key=token)
    assert r.status_code == 429 and "access key" in r.json()["message"]


@pytest.mark.parametrize("kind", ["malformed", "unknown", "expired"])
def test_a_bad_key_gets_401_without_a_model_call(kind: str) -> None:
    def no_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise AssertionError("a refused question must not call the model")

    usage, clock, _, client = setup(FunctionModel(no_model))
    token = {"malformed": "ssk_short", "unknown": new_key(), "expired": new_key()}[kind]
    if kind == "expired":
        usage.add_key(token, expires_at=clock.now - timedelta(seconds=1))
    r = ask(client, key=token)
    assert r.status_code == 401 and r.json()["error"] == "invalid_access_key"
    assert usage.runs == []


# ---------------------------------------------------------------- the daily cap


def test_the_daily_cap_returns_503_and_the_examples_still_work() -> None:
    usage, clock, _, client = setup(cap=0.01)
    usage.seed(4, cost_usd=0.0025)  # $0.01 spent today
    r = ask(client, ip=OTHER_IP)
    assert r.status_code == 503 and r.json()["error"] == "daily_cap_reached"
    assert int(r.headers["retry-after"]) == 12 * 60 * 60  # noon to midnight UTC
    assert client.get("/examples").status_code == 200
    assert client.get("/cells/436U_892L").status_code == 200

    clock.now += timedelta(hours=12)  # a new UTC day
    assert ask(client, ip=OTHER_IP).status_code == 200


def test_key_holders_have_their_own_daily_cap() -> None:
    usage, _, _, client = setup(cap=0.01)
    token = new_key()
    key_id = usage.add_key(token)
    usage.seed(4, cost_usd=0.0025)
    assert ask(client, key=token).status_code == 200  # visitors' spend doesn't stop key holders
    usage.seed(4, cost_usd=0.0025, key_id=key_id)
    r = ask(client, key=token)
    assert r.status_code == 503 and r.json()["error"] == "daily_cap_reached"


def test_an_unreachable_usage_store_pauses_live_questions_only() -> None:
    usage, _, _, client = setup()
    usage.down = True
    r = ask(client)
    assert r.status_code == 503 and r.json()["error"] == "limits_unavailable"
    assert client.get("/examples").status_code == 200


# ---------------------------------------------------------------- the usage log


def test_each_run_is_logged_with_its_status_cost_and_trace(capfire) -> None:
    usage, _, _, client = setup()
    body = ask(client).json()
    ((_, run),) = usage.runs
    assert (run.status, run.question, run.trace_id) == ("ok", QUESTION, body["trace_id"])
    assert run.ip_hash == hash_ip(IP, SECRET) and run.key_id is None
    assert run.model == body["usage"]["model"] and run.latency_ms == body["usage"]["latency_ms"]
    assert run.cost_usd == MAX_COST_USD  # the FunctionModel has no price, so the run counts at the per-query cap


def test_a_provider_failure_is_logged_once(capfire) -> None:
    def overloaded(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise ModelHTTPError(status_code=529, model_name="scripted", body={"error": "overloaded"})

    usage, _, _, client = setup(FunctionModel(overloaded))
    assert ask(client).status_code == 502
    ((_, run),) = usage.runs
    assert (run.status, run.cost_usd) == ("provider_error", 0.0) and run.trace_id


def test_a_failed_usage_record_still_returns_the_answer() -> None:
    usage, _, _, client = setup()

    async def fail(run: RunRecord) -> None:
        raise UsageUnavailable("Supabase POST /scout_runs failed (500)")

    usage.record = fail  # type: ignore[method-assign]
    assert ask(client).status_code == 200


def test_raw_ips_and_keys_reach_neither_the_database_nor_a_span() -> None:
    exporter = TestExporter()
    logfire.configure(
        send_to_logfire=False,
        console=False,
        additional_span_processors=[SimpleSpanProcessor(exporter)],
        scrubbing=scrubbing(),
    )
    usage, _, _, client = setup()
    token = new_key()
    usage.add_key(token)
    assert ask(client, key=token).status_code == 200
    assert ask(client, key="ssk_malformed").status_code == 401

    stored = json.dumps([r.__dict__ for _, r in usage.runs])
    spans = json.dumps([s["attributes"] for s in exporter.exported_spans_as_dict()], default=str)
    assert any(s["name"] == "POST /scout" for s in exporter.exported_spans_as_dict())
    for raw in (IP, token, "ssk_malformed"):
        assert raw not in stored and raw not in spans, raw


# ---------------------------------------------------------------- the Supabase client


def supabase(handler) -> tuple[SupabaseUsage, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(record))
    return SupabaseUsage("https://example.supabase.co/", "sb_secret_test", client=client), seen


@pytest.mark.anyio
async def test_supabase_sends_the_secret_key_on_apikey_only() -> None:
    usage, seen = supabase(lambda r: httpx.Response(200, json=[]))
    assert await usage.find_key("abc") is None
    (request,) = seen
    assert request.headers["apikey"] == "sb_secret_test" and "authorization" not in request.headers
    assert request.url.path == "/rest/v1/access_keys" and request.url.params["key_hash"] == "eq.abc"


@pytest.mark.anyio
async def test_supabase_queries_an_ips_unkeyed_runs_or_a_keys_runs() -> None:
    rows = [{"created_at": "2026-12-11T11:55:00.123456+00:00"}]
    usage, seen = supabase(lambda r: httpx.Response(200, json=rows))
    assert await usage.recent_runs(NOON - timedelta(hours=1), "iphash", None, 5) == [
        datetime(2026, 12, 11, 11, 55, 0, 123456, tzinfo=UTC)
    ]
    await usage.recent_runs(NOON - timedelta(hours=1), "iphash", "key-1", 50)
    by_ip, by_key = (dict(r.url.params) for r in seen)
    assert by_ip == {
        "select": "created_at",
        "created_at": "gt.2026-12-11T11:00:00+00:00",
        "order": "created_at.desc",
        "limit": "5",
        "ip_hash": "eq.iphash",
        "key_id": "is.null",
    }
    assert by_key["key_id"] == "eq.key-1" and "ip_hash" not in by_key and by_key["limit"] == "50"


@pytest.mark.anyio
async def test_supabase_sums_spend_through_the_rpc_and_records_runs() -> None:
    usage, seen = supabase(lambda r: httpx.Response(200, json=0.0125) if "rpc" in r.url.path else httpx.Response(201))
    assert await usage.spent_since(utc_day_start(NOON), keyed=True) == 0.0125
    run = RunRecord("iphash", None, QUESTION, "m", 0.002, 900, "ok", "t" * 32)
    await usage.record(run)
    rpc, insert = seen
    assert rpc.url.path == "/rest/v1/rpc/scout_spent_since"
    assert json.loads(rpc.content) == {"since": "2026-12-11T00:00:00+00:00", "keyed": True}
    assert insert.headers["prefer"] == "return=minimal" and json.loads(insert.content)["ip_hash"] == "iphash"


@pytest.mark.anyio
async def test_a_supabase_error_names_no_hash() -> None:
    usage, _ = supabase(lambda r: httpx.Response(500, text="internal error for key_hash secrethash"))
    with pytest.raises(UsageUnavailable) as e:
        await usage.find_key("secrethash")
    assert "secrethash" not in str(e.value) and "500" in str(e.value)


def test_limits_from_env_is_required_when_deployed(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("SUPABASE_URL", "SUPABASE_SECRET_KEY", "IP_HASH_SECRET"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(RuntimeError, match="IP_HASH_SECRET"):
        limits_from_env(required=True)
    assert limits_from_env(required=False) is None
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_test")
    monkeypatch.setenv("IP_HASH_SECRET", SECRET)
    monkeypatch.setenv("DAILY_SPEND_CAP_USD", "1.5")
    limits = limits_from_env(required=True)
    assert limits is not None and limits.daily_cap_usd == 1.5
